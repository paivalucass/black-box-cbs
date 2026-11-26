"""Missing observer libraries are built through the real environment launcher."""
import subprocess
import pytest
from designer import runner,drops

@pytest.fixture
def workspace(tmp_path,monkeypatch):
    root=tmp_path/'application';(root/'src').mkdir(parents=True)
    monkeypatch.setattr(runner,'ROOT',root);monkeypatch.setattr(runner,'WORKSPACE',tmp_path);monkeypatch.setattr(runner,'DATA',tmp_path/'var')
    return root

def test_existing_library_does_not_build(workspace,monkeypatch):
    path=workspace/'src/libblack_box_cbs.so';path.write_text('library')
    monkeypatch.setattr(subprocess,'run',lambda *a,**k:pytest.fail('Unnecessary build'))
    assert drops.ensure_observer()==path

def test_missing_library_is_built(workspace,monkeypatch):
    calls=[]
    def build(command,**kwargs):
        calls.append(command);(workspace/'src/libblack_box_cbs.so').write_text('library')
    monkeypatch.setattr(runner,'environment_command',lambda command:['opp_env','run','inet-4.7.0','--no-build','-c',command])
    monkeypatch.setattr(subprocess,'run',build)
    assert drops.ensure_observer().is_file()
    assert calls[0][:2]==['opp_env','run']
    assert (runner.DATA/'campaign-observer-build.log').exists()

def test_build_failure_exposes_diagnostics(workspace,monkeypatch):
    def build(command,**kwargs):
        kwargs['stdout'].write('compiler error: example diagnostic\n');kwargs['stdout'].flush()
        raise subprocess.CalledProcessError(1,command)
    monkeypatch.setattr(subprocess,'run',build)
    with pytest.raises(ValueError,match='compiler error: example diagnostic'):drops.ensure_observer()
    assert not (workspace/'src/libblack_box_cbs.so').exists()

def test_stale_observer_is_rebuilt(workspace,monkeypatch):
    import os
    path=workspace/'src/libblack_box_cbs.so';path.write_text('old');os.utime(path,(1,1))
    (workspace/'src/CampaignDropObserver.cc').write_text('new observer')
    def build(*args,**kwargs):path.write_text('rebuilt')
    monkeypatch.setattr(subprocess,'run',build)
    assert drops.ensure_observer().read_text()=='rebuilt'
