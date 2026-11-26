"""Bootstrap the selected Python environment without consuming simulator PYTHONPATH."""
import json
from pathlib import Path
import runpy
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))

if __name__=='__main__':
    if '--check' in sys.argv[1:]:
        import numpy
        import flask
        import pydantic
        print(json.dumps(dict(python=sys.executable,version=sys.version.split()[0],numpy_version=numpy.__version__,numpy_path=numpy.__file__,pydantic_version=pydantic.__version__),indent=2))
    else:
        runpy.run_module('designer.api',run_name='__main__',alter_sys=True)
