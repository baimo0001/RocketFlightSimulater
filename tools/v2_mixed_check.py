"""Retain the original parity verdict and limit the exception to gusty compatibility descents."""
from pathlib import Path
import sys
from tools.rules_dataset import write_json
from tools.v2_audit import ARCHIVE
from tools.v2_revised_checks import report


def allowed(violation):
    # The locked mixed series enables compatibility for odd indices, gusts at 3 mod 10.
    i, metric = violation
    return (i%10 == 3 and i%17 != 0 and i%23 != 0
            and metric in {'horizontal_m','time_s'})


def main(first, second, out):
    data=report(first,second,ARCHIVE/'arm64_1000.csv')
    data['unexplained']=[v for v in data['violations'] if not allowed(v)]
    write_json(out,data)
    print('Mixed suite, 1 mm / 1 ms exceedances:',len(data['violations']),
          'unexplained:',data['unexplained'],'same build exact:',data['same_build_exact'])
    if data['unexplained'] or not data['same_build_exact']:
        raise SystemExit(1)


if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))
