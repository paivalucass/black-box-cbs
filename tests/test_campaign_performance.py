"""Keep the scientific measurement contract while removing pipeline overhead."""
import json
import os
from pathlib import Path
import re
import subprocess
import pytest
from designer.schema import Scenario
from designer.compiler import compile_scenario
from designer.metrics import extract

ROOT=Path(__file__).resolve().parents[1]

def matches(key,pattern):return re.fullmatch(re.escape(pattern).replace(r'\*\*','.*').replace(r'\*','[^.]*'),key) is not None


def test_optimization_records_only_required_native_statistics():
    s=Scenario.model_validate_json((ROOT/'scenarios/06-small-chain.json').read_text());s.experiment.record_link_occupancy=False
    r=compile_scenario(s,recording_profile='optimization');ini=r['files']['omnetpp.ini']
    rules=[line.split(' = ',1) for line in ini.splitlines() if '.statistic-recording = ' in line]
    def enabled(module,stat):return next(value for pattern,value in rules if matches(module+'.'+stat+'.statistic-recording',pattern))=='true'
    for modules in r['manifest']['flow_modules'].values():
        assert enabled(modules['source'],'packetLengths') and enabled(modules['source'],'packets')
        assert not enabled(modules['source'],'dataRate')
        for receiver in modules['receivers'].values():
            assert enabled(receiver['sink'],'packets')
            assert enabled(receiver['recorder'],'meanBitElapsedTimePerPacket')
            assert enabled(receiver['recorder'],'meanTotalBitQueueingTimePerPacket')
            for extra in ['flowDataRate','packetJitter','bitElapsedTimePerRegion','meanBitLifeTimePerPacket']:
                assert not enabled(receiver['recorder'],extra)
    for buffer in r['manifest']['buffers']:assert enabled(buffer['module'],'bufferLength') and enabled(buffer['module'],'addedPackets')
    assert '**.statistic-recording = false' not in compile_scenario(s)['files']['omnetpp.ini']


def test_reduced_observations_preserve_latency_jitter_and_deadline_results(tmp_path):
    s=Scenario.model_validate_json((ROOT/'tests/fixtures/legacy-scenarios/line-1.json').read_text());s.flows=s.flows[:1]
    m=compile_scenario(s)['manifest'];f=s.flows[0];modules=m['flow_modules'][f.id];receiver=next(iter(modules['receivers'].values()))
    vectors=[dict(module=modules['source'],name='packetLengths:vector',time=[.1,.2,.3],value=[800,800,800]),dict(module=receiver['recorder'],name=f'{f.id}:meanBitElapsedTimePerPacket:vector',time=[.101,.203],value=[.001,.003])]
    extra=dict(module=receiver['recorder'],name=f'{f.id}:packetJitter:vector',time=[.101,.203],value=[0,.002])
    metrics=[]
    for name,rows in [('full',vectors+[extra]),('reduced',vectors)]:
        p=tmp_path/(name+'.json');p.write_text(json.dumps({'run':dict(vectors=rows,scalars=[])}));metrics.append(extract(p,s,m))
    assert metrics[0]['flows']==metrics[1]['flows']


def test_server_enters_environment_once_and_preserves_paths(tmp_path):
    directory=tmp_path/'tools';directory.mkdir();counter=tmp_path/'calls'
    git=directory/'git';git.write_text('#!/bin/sh\nexit 0\n');git.chmod(0o755)
    opp=directory/'opp_env';opp.write_text('#!/bin/bash\nprintf "called\\n" >> "$TEST_COUNTER"\nexec bash -c "$5"\n');opp.chmod(0o755)
    python=directory/'backend python';python.write_text('#!/usr/bin/env python3\nimport os,json,sys\nprint(json.dumps(dict(PYTHONPATH=os.environ.get("PYTHONPATH"),TSN_DATA_DIR=os.environ.get("TSN_DATA_DIR"),args=sys.argv[1:])))\n');python.chmod(0o755)
    env=dict(os.environ,PATH=str(directory)+os.pathsep+os.environ['PATH'],TSN_PYTHON=str(python),TSN_DATA_DIR=str(tmp_path/'data with spaces'),TEST_COUNTER=str(counter))
    env.pop('OPP_ENV_VERSION',None);env.pop('OMNETPP_ROOT',None)
    r=subprocess.run(['bash','scripts/serve.sh'],cwd=ROOT,env=env,capture_output=True,text=True,check=True)
    assert counter.read_text().splitlines()==['called']
    data=json.loads(r.stdout)
    assert data['TSN_DATA_DIR']==env['TSN_DATA_DIR'] and data['PYTHONPATH']==env.get('PYTHONPATH')
    assert data['args']==['-E',str(ROOT/'scripts/serve_backend.py')]
    subprocess.run(['bash','scripts/serve.sh','--plain'],cwd=ROOT,env=env,capture_output=True,text=True,check=True)
    assert counter.read_text().splitlines()==['called']

def test_backend_ignores_foreign_python_packages_without_stripping_child_environment(tmp_path):
    import sys
    foreign=tmp_path/'python313';(foreign/'numpy').mkdir(parents=True)
    (foreign/'numpy/__init__.py').write_text("raise RuntimeError('Foreign NumPy was imported')")
    env=dict(os.environ,PYTHONPATH=str(foreign),PYTHONHOME=str(tmp_path/'nonexistent-python313-home'),TSN_PYTHON=sys.executable)
    result=subprocess.run(['bash','scripts/serve.sh','--plain','--check'],cwd=ROOT,env=env,capture_output=True,text=True,check=True)
    data=json.loads(result.stdout)
    assert data['python']==sys.executable
    assert not data['numpy_path'].startswith(str(foreign))
    # Verify that Python ignores these settings for its own imports, while a
    # native child process still inherits the simulator's original environment.
    command=['/bin/sh','-c','printf "%s" "$PYTHONPATH"']
    script='import subprocess; print(subprocess.check_output('+repr(command)+',text=True))'
    child=subprocess.run([sys.executable,'-E','-c',script],env=env,text=True,capture_output=True,check=True)
    assert child.stdout.strip()==str(foreign)

def test_wrapped_backend_check_uses_selected_python_under_foreign_import_settings(tmp_path):
    import sys
    tools=tmp_path/'tools';tools.mkdir()
    git=tools/'git';git.write_text('#!/bin/sh\nexit 0\n');git.chmod(0o755)
    foreign=tmp_path/'foreign';(foreign/'numpy').mkdir(parents=True)
    (foreign/'numpy/__init__.py').write_text("raise RuntimeError('wrong interpreter packages')")
    opp=tools/'opp_env';opp.write_text('#!/bin/bash\nexport PYTHONPATH="$FOREIGN_PACKAGE_PATH"\nexport PYTHONHOME="$FOREIGN_PACKAGE_PATH"\nexec bash -c "$5"\n');opp.chmod(0o755)
    env=dict(os.environ,PATH=str(tools)+os.pathsep+os.environ['PATH'],TSN_PYTHON=sys.executable,FOREIGN_PACKAGE_PATH=str(foreign))
    env.pop('OPP_ENV_VERSION',None);env.pop('OMNETPP_ROOT',None)
    result=subprocess.run(['bash','scripts/serve.sh','--check'],cwd=ROOT,env=env,text=True,capture_output=True,check=True,timeout=10)
    data=json.loads(result.stdout)
    assert data['python']==sys.executable and not data['numpy_path'].startswith(str(foreign))


def test_invalid_workspace_git_marker_reuses_native_install_with_private_state(tmp_path):
    workspace = tmp_path / 'workspace with spaces'
    scripts = workspace / 'black-box-cbs' / 'scripts'
    scripts.mkdir(parents=True)
    launcher = scripts / 'run-opp-env.sh'
    launcher.write_text((ROOT / 'scripts/run-opp-env.sh').read_text())
    (workspace / '.git').mkdir()
    (workspace / '.opp_env_workspace').mkdir()
    omnet, inet = (workspace / name for name in ['omnetpp-6.4.0', 'inet-4.7.0'])
    for project, binary in [(omnet, 'bin/opp_run'), (inet, 'src/libINET.so')]:
        (project / '.opp_env').mkdir(parents=True)
        (project / '.opp_env/state').write_text('{}')
        (project / binary).parent.mkdir()
        (project / binary).touch(mode=0o755)

    tools = tmp_path / 'tools'
    tools.mkdir()
    opp = tools / 'opp_env'
    opp.write_text('''#!/bin/bash
set -euo pipefail
[[ $2 == -w ]]
if [[ $1 == init ]]; then
    [[ $4 == --nixless-workspace ]]
    printf '%s' "$3" > "$WORKSPACE_RECORD"
else
    [[ $1 == run && $3 == "$(cat "$WORKSPACE_RECORD")" ]]
    [[ $4 == inet-4.7.0 && $5 == --no-build && $6 == -c ]]
    [[ -L $3/omnetpp-6.4.0/bin && -L $3/inet-4.7.0/src ]]
    state="$3/omnetpp-6.4.0/.opp_env/state"
    [[ ! -L $state && $(cat "$state") == '{}' ]]
    printf '%s' '{"modified":true}' > "$state"
    exec bash -c "$7"
fi
''')
    opp.chmod(0o755)
    record = tmp_path / 'temp-workspace'
    env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'],
               TMPDIR=str(tmp_path), WORKSPACE_RECORD=str(record))
    result = subprocess.run(
        ['bash', str(launcher), 'printf "%s\\n" "$OMNETPP_ROOT" "$INET_ROOT"'],
        env=env, text=True, capture_output=True, check=True,
    )
    assert result.stdout.splitlines() == [str(omnet), str(inet)]
    assert (omnet / '.opp_env/state').read_text() == '{}'
    assert (workspace / '.git').is_dir()
    assert not Path(record.read_text()).exists()


@pytest.mark.parametrize('inherited', [None, '/existing runtime/lib'])
def test_native_launches_use_active_libraries_even_with_relocated_observer(tmp_path, monkeypatch, inherited):
    from designer import runner

    inet = tmp_path / "INET's install"
    omnet = tmp_path / 'OMNeT install'
    inet.mkdir()
    (inet / '.nedexclusions').write_text('inet.emulation\n')
    (omnet / 'bin').mkdir(parents=True)
    executable = omnet / 'bin/opp_run'
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$LD_LIBRARY_PATH" "$@"\n')
    executable.chmod(0o755)
    for key, path in [('INET_ROOT', inet), ('OMNETPP_ROOT', omnet), ('BLACK_BOX_CBS_ROOT', tmp_path)]:
        monkeypatch.setenv(key, str(path))
    if inherited is None:
        monkeypatch.delenv('LD_LIBRARY_PATH', raising=False)
    else:
        monkeypatch.setenv('LD_LIBRARY_PATH', inherited)

    scenario = Scenario.model_validate_json((ROOT / 'scenarios/06-small-chain.json').read_text())
    scenario.experiment.record_confirmed_drops = True
    files = compile_scenario(scenario)['files']
    for name in ['manifest.json', 'run.sh']:
        (tmp_path / name).write_text(files[name])
    observer = tmp_path / 'src/libblack_box_cbs.so'
    expected_path = os.pathsep.join(str(path) for path in [inet / 'src', omnet / 'lib', inherited] if path)
    for command in [['bash', '-c', runner.simulation_script(tmp_path, observer)], ['bash', str(tmp_path / 'run.sh')]]:
        args = subprocess.check_output(command, text=True).splitlines()
        assert args[0] == expected_path
        assert str(observer) in args


def test_native_startup_error_is_visible_in_job_status(tmp_path):
    from designer import runner

    command = ['bash', '-c', 'printf "%s\\n" "<!> Error: libINET.so: cannot open shared object file"; exit 1']
    with pytest.raises(RuntimeError, match=r'Process exited with code 1: libINET\.so: cannot open shared object file'):
        runner.execute('test-library-load-failure', tmp_path, command, 'run.log')
