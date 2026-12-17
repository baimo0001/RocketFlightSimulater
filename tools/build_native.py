"""Optional accelerator. Run from the repository root after installing build dependencies."""
from Cython.Build import cythonize
from setuptools import Extension,setup
import sys

flags=['/fp:strict'] if sys.platform=='win32' else ['-ffp-contract=off']
setup(name='nebula-equations',version='0.1',packages=[],
      ext_modules=cythonize([Extension('rocket._point',['rocket/_point.pyx'],extra_compile_args=flags)],
                           build_dir='build/cython',compiler_directives={'language_level':3}))
