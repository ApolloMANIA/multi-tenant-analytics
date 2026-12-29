from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from app.cache import cached, invalidate
from app.deps import AdminEditor, AdminUser, CurrentUser, RLSSession
from app.schemas import DailyRevenuePoint, ProductRankRow, TenantComparisonRow

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/daily-revenue", response_model=list[DailyRevenuePoint])
def daily_revenue(payload: CurrentUser, db: RLSSession, days: int = 30) -> list[DailyRevenuePoint]:
    """Window functions: LAG for day-over-day delta + running total within tenant."""
    sql = text(
        """
        WITH daily AS (
            SELECT
                sale_date,
                SUM(revenue)::float AS revenue,
                SUM(units_sold)::int AS units_sold,
                SUM(order_count)::int AS order_count
            FROM daily_sales
            WHERE tenant_id = CAST(:tenant_id AS uuid)
              AND sale_date >= (CURRENT_DATE - CAST(:days AS int))
            GROUP BY sale_date
        ),
        windowed AS (
            SELECT
                sale_date::text AS sale_date,
                revenue,
                units_sold,
                order_count,
                LAG(revenue) OVER (ORDER BY sale_date) AS prev_day_revenue,
                revenue - LAG(revenue) OVER (ORDER BY sale_date) AS revenue_delta,
                SUM(revenue) OVER (ORDER BY sale_date
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_revenue
            FROM daily
        )
        SELECT * FROM windowed ORDER BY sale_date
        """
    )
    days = max(1, min(days, 365))
    params = {"tenant_id": payload.tenant_id, "days": days}
    return cached(
        payload.tenant_id,
        f"daily-revenue:{days}",
        lambda: [DailyRevenuePoint(**r) for r in db.execute(sql, params).mappings()],
    )


@router.get("/product-ranks", response_model=list[ProductRankRow])
def product_ranks(payload: CurrentUser, db: RLSSession, limit: int = 10) -> list[ProductRankRow]:
    """RANK() window function for top products within the caller's tenant."""
    sql = text(
        """
        WITH ranked AS (
            SELECT
                product_name,
                category,
                SUM(revenue)::float AS revenue,
                SUM(units_sold)::int AS units_sold,
                RANK() OVER (ORDER BY SUM(revenue) DESC) AS rank_in_tenant
            FROM daily_sales
            WHERE tenant_id = CAST(:tenant_id AS uuid)
            GROUP BY product_name, category
        )
        SELECT * FROM ranked
        WHERE rank_in_tenant <= :limit
        ORDER BY rank_in_tenant
        """
    )
    limit = max(1, min(limit, 50))
    params = {"tenant_id": payload.tenant_id, "limit": limit}
    return cached(
        payload.tenant_id,
        f"product-ranks:{limit}",
        lambda: [ProductRankRow(**r) for r in db.execute(sql, params).mappings()],
    )


@router.get("/tenant-comparison", response_model=list[TenantComparisonRow])
def tenant_comparison(payload: AdminUser, db: RLSSession) -> list[TenantComparisonRow]:
    """Cross-tenant rollup — platform admin only (RLS + role gate)."""
    if not payload.is_platform_admin:
        raise HTTPException(status_code=403, detail="Platform admin required for cross-tenant view")

    sql = text(
        """
        SELECT
            t.id AS tenant_id,
            t.name AS tenant_name,
            COALESCE(SUM(m.revenue), 0)::float AS revenue,
            COALESCE(SUM(m.units_sold), 0)::int AS units_sold,
            COALESCE(SUM(m.order_count), 0)::int AS order_count
        FROM tenants t
        LEFT JOIN daily_sales m ON m.tenant_id = t.id
        GROUP BY t.id, t.name
        ORDER BY revenue DESC
        """
    )
    return cached(
        "platform",
        "tenant-comparison",
        lambda: [TenantComparisonRow(**r) for r in db.execute(sql).mappings()],
    )


@router.post("/refresh-materialized-view")
def refresh_mv(payload: AdminEditor, db: RLSSession) -> dict[str, str]:
    db.execute(text("SELECT refresh_daily_sales()"))
    db.commit()  # publish the new rows before dropping the cached ones
    invalidate()
    return {"status": "refreshed"}
