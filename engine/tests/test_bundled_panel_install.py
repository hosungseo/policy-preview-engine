"""An empty user directory can run the installed engine without a download."""
import hashlib
import json
import os
from pathlib import Path
import pytest
from pp import bundle_db,config,mcp_setup,personas,service
from test_multi_provider_mock_e2e import fake_vendors


@pytest.fixture
def fresh_user(tmp_path,monkeypatch):
    for key in list(os.environ):
        if key.startswith(('PP_','XDG_')) or key.endswith('API_KEY'):monkeypatch.delenv(key,raising=False)
    home=tmp_path/'home';home.mkdir()
    monkeypatch.setenv('HOME',str(home))
    monkeypatch.setenv('APPDATA',str(home/'AppData/Roaming'))
    return home


def test_packaged_panel_is_pinned_and_cached_under_user_data(fresh_user):
    from pp import panel_resources,attribution
    path=bundle_db.bundle_path()
    assert path.is_relative_to(config.data_dir())
    assert path.exists() and mcp_setup.panel_ready()
    meta=json.loads(path.with_name(path.name+'.meta.json').read_text())
    assert meta['source_revision']=='ada0f5b53a38bb5a30cce09358adde883c1ab63a'
    assert 'CC BY 4.0' in json.dumps(meta['attribution'])
    assert panel_resources.ensure('context').is_relative_to(config.data_dir())
    assert personas.population(personas.connect())['total']==20000
    stamp=path.stat().st_mtime_ns
    assert bundle_db.bundle_path()==path and path.stat().st_mtime_ns==stamp
    path.write_bytes(b'corrupt cached copy')
    assert hashlib.sha256(bundle_db.bundle_path().read_bytes()).hexdigest()==panel_resources.manifest()['files']['panel']['sha256']


def test_drifted_package_refuses_before_build(fresh_user,monkeypatch):
    from pp import panel_resources
    original=panel_resources.resource_bytes
    monkeypatch.setattr(panel_resources,'resource_bytes',lambda name:b'wrong' if name=='panel' else original(name))
    with pytest.raises(config.DataMissing,match='integrity'):
        panel_resources.ensure('panel')
    assert not list(config.data_dir().glob('panel-20k.*.db'))


def test_fresh_home_real_mode_with_fake_default_vendors(fake_vendors,tmp_path,monkeypatch):
    home=tmp_path/'fresh-home';home.mkdir()
    for key in ('PP_PERSONA_DB','PP_PERSONA_SOURCE','PP_DATA_DIR','PP_DECISION_PROVIDER','PP_SENTENCE_PROVIDER'):
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('HOME',str(home));monkeypatch.setenv('APPDATA',str(home/'AppData/Roaming'))
    assert not config.persona_db().exists()
    result=service.run_policy('교통비를 지원하는 가상 공개 정책안입니다.',sample=3,decision_sample=5)
    assert result['conditions']['source']['population']==20000
    assert result['conditions']['source']['source_revision']=='ada0f5b53a38bb5a30cce09358adde883c1ab63a'
    assert any(r.spec.provider=='anthropic' for r in fake_vendors)
    assert any(r.spec.provider=='upstage' and r.spec.model=='solar-decide' for r in fake_vendors)
    assert result['budget']['cost_status']=='known'


def test_setup_names_both_default_keys_and_optional_jev(fresh_user,monkeypatch):
    got=mcp_setup.check_setup()
    assert got['panel']['available']
    assert not got['ready']
    assert got['roles']['sentence']['key_env']=='ANTHROPIC_API_KEY'
    assert got['roles']['decision']['key_env']=='UPSTAGE_API_KEY'
    assert {'missing_model_key','missing_upstage_key'}<={p['code'] for p in got['problems']}
    assert all(word in got['summary']['text'] for word in ('ANTHROPIC_API_KEY','UPSTAGE_API_KEY','Jev','선택','실측 전'))
    assert 'build_panel' not in str(got)
    monkeypatch.setenv('ANTHROPIC_API_KEY','fixture-presence-only')
    monkeypatch.setenv('UPSTAGE_API_KEY','fixture-presence-only')
    assert mcp_setup.check_setup()['ready_by_kind']['ask']
