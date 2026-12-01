"""Owner-reported: the SAP sample's CSV files were empty on an existing installation. At start-up `main.repair_sample_files`
copies back a bundled sample's files that are 0 bytes (or all of them when the folder has none) from the app's own copy and
reloads the schema - and never touches a file that has content."""

def test_empty_sample_files_are_restored_and_others_left_alone(client):  # noqa: ARG001 - the app (and its samples) must exist
    from app import config, main
    from app.db import SessionLocal
    from app.models import Connection
    from sqlalchemy import select
    with SessionLocal() as db:
        sap = db.scalar(select(Connection).where(Connection.name == "Sample: SAP Sales & Finance"))
    folder = config.FILES_DIR / str(sap.id)
    bundled = config.BASE_DIR / "sample_data" / "sap"
    (folder / "VBRK.csv").write_bytes(b"")                                       # emptied, as on the owner's computer
    (folder / "T001.csv").write_text("BUKRS,BUTXT\n1000,Kept as it is\n")        # changed but not empty: never overwritten
    main.repair_sample_files()
    assert (folder / "VBRK.csv").stat().st_size == (bundled / "VBRK.csv").stat().st_size
    assert "Kept as it is" in (folder / "T001.csv").read_text()
    (folder / "T001.csv").write_bytes((bundled / "T001.csv").read_bytes())       # put the sample back for the other tests
    with SessionLocal() as db:
        tables = {t["name"].lower() for t in db.get(Connection, sap.id).schema_json["tables"]}
    assert "vbrk" in tables
