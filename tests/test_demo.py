"""The demo's notebooks, run against small SQLite copies of the three source databases (CI runs them on the real ones)."""
import sqlite3
from pathlib import Path

import pytest

from conftest import make_user
from litebricks.notebooks.format import dump, parse

FOLDER = Path(__file__).parents[1] / "infrastructure" / "non-prod" / "example-sources" / "notebooks"
ORDER = ["load_orders", "load_customers", "load_products", "clean_orders", "clean_customers", "clean_products",
         "gold_daily_sales", "gold_revenue_by_country"]
SOURCES = {
    "shop_mysql": ["CREATE TABLE orders (order_id INT, customer_id INT, product_id INT, quantity INT, status TEXT, order_ts TIMESTAMP)",
                   "INSERT INTO orders VALUES (1,1,1,2,'Shipped ','2024-01-01 10:00:00'), (2,2,1,1,'COMPLETED','2024-01-02 10:00:00'),"
                   " (3,1,2,5,'cancelled','2024-01-02 11:00:00'), (4,1,2,0,'shipped','2024-01-02 11:00:00')"],
    "crm_postgres": ["CREATE TABLE customers (change_id INT, customer_id INT, full_name TEXT, email TEXT, country TEXT, segment TEXT, updated_at TIMESTAMP)",
                     "INSERT INTO customers VALUES (1,1,' ann lee ','A@X.com','vn','b2c','2024-01-01 00:00:00'),"
                     " (2,1,'ANN LEE','a@x.com ','sg','b2c','2024-02-01 00:00:00'), (3,2,'bo','B@x.com','vn','b2b','2024-01-01 00:00:00')"],
    "erp_sqlserver": ["CREATE TABLE products (product_id INT, sku TEXT, name TEXT, category TEXT, unit_price REAL, is_active INT)",
                      "INSERT INTO products VALUES (1,'a','A','HOME',10.0,1), (2,'b','B','home ',5.0,1), (3,'c','C','Toys',1.0,0)"],
}


@pytest.fixture
def demo(rt, tmp_path):
    admin, user = rt.principal("admin"), make_user(rt, "demo")
    for name, statements in SOURCES.items():
        with sqlite3.connect(tmp_path / f"{name}.db") as c:
            for s in statements:
                c.execute(s)
        rt.connections.create(admin, name, "sqlite", {"path": str(tmp_path / f"{name}.db")}, None)
        rt.catalog.grant(admin, "connection", name, "demo", ["USE CONNECTION"])
    for n in ORDER:
        rt.workspace.write(user, f"Users/demo/{n}.nb.py", (FOLDER / f"{n}.nb.py").read_text().replace("dbo.products", "products"))
    return user


def test_files_are_tidy_and_use_no_library():
    files = sorted(FOLDER.glob("*.nb.py"))
    assert sorted(ORDER) == [f.name.removesuffix(".nb.py") for f in files]
    for f in files:
        text = f.read_text()
        assert "litebricks" not in text and dump(parse(text)) == text, f.name


def test_demo_in_one_job_twice(rt, demo):
    deps = {"clean_orders": ["load_orders"], "clean_customers": ["load_customers"], "clean_products": ["load_products"],
            "gold_daily_sales": ["clean_orders", "clean_products"],
            "gold_revenue_by_country": ["clean_orders", "clean_customers", "clean_products"]}
    job = rt.jobs.create_job(demo, "demo", [{"task_key": n, "file_path": f"Users/demo/{n}.nb.py", "depends_on": deps.get(n, [])}
                                            for n in ORDER])
    for _ in range(2):          # running it again changes nothing
        run = rt.jobs.wait(rt.jobs.run_now(demo, job["id"])["id"], 120)
        bad = [t["task_key"] for t in run["tasks"] if t["status"] != "SUCCESS"]
        assert not bad, rt.jobs.task_log(demo, run["id"], bad[0])["text"]

        def q(sql):
            return rt.sql.execute(demo, sql, "demo", "raw").rows
        assert q("SELECT count(*) FROM raw.orders") == [[4]]
        assert q("SELECT order_id, status FROM silver.orders ORDER BY 1") == [[1, "shipped"], [2, "completed"], [3, "cancelled"]]
        assert q("SELECT full_name, email, country FROM silver.customers ORDER BY customer_id") == [
            ["Ann Lee", "a@x.com", "SG"], ["Bo", "b@x.com", "VN"]]
        assert q("SELECT category, sum(revenue) FROM gold.daily_sales GROUP BY 1") == [["Home", 30.0]]
        assert q("SELECT country, revenue FROM gold.revenue_by_country ORDER BY 1") == [["SG", 20.0], ["VN", 10.0]]
    edges = {(r["source"], r["target"]) for r in rt.store.query("SELECT source, target FROM lineage")}
    assert {("connection:shop_mysql", "volume:demo.raw.files"), ("volume:demo.raw.files", "demo.raw.orders"),
            ("demo.raw.orders", "demo.silver.orders"), ("demo.raw.customers", "demo.silver.customers"),
            ("demo.silver.customers", "demo.gold.revenue_by_country")} <= edges
