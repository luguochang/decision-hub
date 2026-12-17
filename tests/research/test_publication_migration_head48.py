"""Private parser/real Alembic chain; no DB, migration or product launch."""
from pathlib import Path
import ast
import importlib.util
import shutil
import sys

from alembic.script import ScriptDirectory
from alembic.script.revision import RangeNotAncestorError
import pytest

ROOT=Path('E:/project/study/codex/dsh/decision-hub')
DEV=Path(__file__).resolve().parents[2]
HERE=DEV/'artifacts/market-risk-implementation-20261007/B2/report-serving-r3-48'
RELATIVE='tools/acceptance/upgrade_market_risk_schema.py'

@pytest.fixture
def tool():
    spec=importlib.util.spec_from_file_location('private_schema_head48',HERE/'migration-source'/RELATIVE)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module

def test_explicit_current0090_parser_accepted(tool,monkeypatch,tmp_path):
    monkeypatch.setattr(sys,'argv',['private-schema-head','--probe','--database',str(tmp_path/'never-open.sqlite'),
        '--output',str(tmp_path/'never-created'),'--target','0091_research_publication_bundles',
        '--expected-head','0090_history_model_qualification_v3'])
    args=tool.parse_args()
    assert args.probe and not args.apply
    assert args.expected_head=='0090_history_model_qualification_v3'
    assert args.target=='0091_research_publication_bundles'
    assert not args.database.exists() and not args.output.exists()

@pytest.mark.parametrize('head',['0089_history_outcome_v2','0091_research_publication_bundles'])
def test_unregistered_or_target_as_prior_head_rejected(tool,monkeypatch,tmp_path,head):
    monkeypatch.setattr(sys,'argv',['private-schema-head','--probe','--database',str(tmp_path/'never-open.sqlite'),
        '--output',str(tmp_path/'never-created'),'--target','0091_research_publication_bundles','--expected-head',head])
    with pytest.raises(SystemExit) as error:tool.parse_args()
    assert error.value.code==2
    assert not (tmp_path/'never-open.sqlite').exists()

def test_real_declared_revision_chain_is_single_upgrade(tmp_path):
    versions=tmp_path/'versions';versions.mkdir()
    for source in (ROOT/'migrations/versions').glob('*.py'):shutil.copyfile(source,versions/source.name)
    source=HERE/'source02/migrations/versions/0091_research_publication_bundles.py'
    shutil.copyfile(source,versions/source.name)
    scripts=ScriptDirectory(str(tmp_path))
    assert scripts.get_heads()==['0091_research_publication_bundles']
    assert [s.revision for s in scripts.iterate_revisions('0091_research_publication_bundles',
        '0090_history_model_qualification_v3')]==['0091_research_publication_bundles']
    with pytest.raises(RangeNotAncestorError):
        list(scripts.iterate_revisions('0090_history_model_qualification_v3','0091_research_publication_bundles'))

def test_all_safety_functions_and_standard_stopped_guard_remain_exact():
    def parts(path):
        raw=path.read_text(encoding='utf-8');tree=ast.parse(raw)
        functions={n.name:ast.get_source_segment(raw,n) for n in tree.body if isinstance(n,ast.FunctionDef)}
        guard=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id=='STOPPED_GUARD' for t in n.targets))
        return functions,guard
    assert parts(ROOT/RELATIVE)==parts(HERE/'migration-source'/RELATIVE)
