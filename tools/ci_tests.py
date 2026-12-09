"""Run each GUI test with its own Cocoa Tk interpreter on macOS."""

import subprocess
import sys
import unittest


def cases(suite):
    for entry in suite:
        if isinstance(entry, unittest.TestSuite):
            yield from cases(entry)
        else:
            yield entry


def main():
    found = unittest.defaultTestLoader.discover('tests')
    if sys.platform != 'darwin':
        return not unittest.TextTestRunner(verbosity=2).run(found).wasSuccessful()

    core = unittest.TestSuite()
    gui = []
    for test in cases(found):
        if test.id().startswith(('test_gui.', 'test_dispersion_gui.', 'test_calibration_gui.')):
            gui.append(test.id())
        else:
            core.addTest(test)
    success = unittest.TextTestRunner(verbosity=2).run(core).wasSuccessful()
    for test_id in gui:
        print(test_id, flush=True)
        try:
            subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                            '-p', test_id.split('.')[0] + '.py', '-k', test_id, '-v'], timeout=45, check=True)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            success = False
            print(f'Failed or timed out: {test_id}', file=sys.stderr, flush=True)
    return not success


if __name__ == '__main__':
    raise SystemExit(main())
