import pytest

from app.agent import Agente
from app.catalog import cargar
from app.config import ROOT, Settings
from app.llm.scripted import ScriptedProvider
from app.memory import Store
from app.skills import cargar_skill

DATA = str(ROOT / "data" / "negocios")


@pytest.fixture
def settings(tmp_path):
    return Settings(llm_provider="scripted", db_path=str(tmp_path / "t.sqlite"), traces_path=str(tmp_path / "t.jsonl"),
                    data_dir=DATA, kapso_api_key="")


@pytest.fixture
def store(settings):
    return Store(settings.db_path, settings.traces_path)


@pytest.fixture
def cat():
    return cargar("grupotobaut", DATA)


@pytest.fixture
def agente(settings, store):
    return Agente(settings, store, ScriptedProvider(), cargar_skill("ventas-fabrica-papel"))
