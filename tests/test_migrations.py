from alembic.config import Config
from alembic.script import ScriptDirectory


def test_alembic_revision_graph_has_one_linear_head():
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))

    assert len(scripts.get_heads()) == 1
    patient_correction = scripts.get_revision("20260819_15")
    assert patient_correction is not None
    assert patient_correction.down_revision == "20260820_15"
    assert scripts.get_revision("20260820_15") is not None
