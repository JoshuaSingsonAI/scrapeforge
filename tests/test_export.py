import sys
import shutil
from pathlib import Path
import pandas as pd
import orjson

sys.path.insert(0, str(Path(__file__).parent.parent))
from exporter import export_excel
from config import ScrapeConfig, ListingConfig, FieldSelector
from db import init_db, create_job, save_result, insert_links, get_pending_links

def test_export_excel():
    db_path = Path("test_db.sqlite")
    out_dir = Path("test_out")
    if db_path.exists():
        db_path.unlink()
    if out_dir.exists():
        shutil.rmtree(out_dir)

    init_db(db_path)
    job_id = create_job("https://example.com", "test.json", "test_out", db_path)
    insert_links(job_id, ["https://example.com/1", "https://example.com/2"], db_path)
    
    pending = get_pending_links(job_id, db_path=db_path)
    
    save_result(pending[0]["id"], orjson.dumps({"_url": "https://example.com/1", "title": "Item 1", "price": "100"}).decode(), db_path)
    save_result(pending[1]["id"], orjson.dumps({"_url": "https://example.com/2", "title": "Item 2", "price": "200"}).decode(), db_path)
    
    cfg = ScrapeConfig(
        site_domain="example.com",
        version="1.0",
        listing=ListingConfig(item_link_selector="a"),
        detail=[FieldSelector(field="title", selector="h1"), FieldSelector(field="price", selector=".price")]
    )
    
    excel_path = export_excel(job_id, cfg, out_dir, db_path)
    
    assert excel_path.exists()
    
    df = pd.read_excel(excel_path)
    assert len(df) == 2
    assert list(df.columns) == ["_url", "title", "price"]
    assert df.iloc[0]["title"] == "Item 1"
    
    print("test_export_excel PASSED")

if __name__ == "__main__":
    test_export_excel()
