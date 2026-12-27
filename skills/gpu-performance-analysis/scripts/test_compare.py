import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import compare


TIMING = 's,r,v,t\na,1,A,2\na,1,B-x,12\na,2,B-x,11\na,2,A,10\na,3,A,20\na,3,B-x,19\n'
CLOCK = 'scene,run,pstate,graphics,memory\na,1-A,P0,100,100\na,1-B-x,P0,105,100\na,2-A,P0,100,100\na,2-B-x,P1,106,100\na,3-A,P0,100,100\n'


class CompareTest(unittest.TestCase):
    def run_cli(self, timing=TIMING, clocks=CLOCK, extra=(), expected=0):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            src = Path(tmp) / 't.csv'
            src.write_text(timing, encoding='utf-8-sig')
            args = [str(src), '--keys', 's', 'r', 'v', '--baseline', 'A', '--metrics', 't']
            if clocks is not None:
                telemetry = Path(tmp) / 'c.csv'
                telemetry.write_text(clocks, encoding='utf-8')
                args += ['--clocks', str(telemetry)]
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                try:
                    code = compare.main(args + list(extra))
                except SystemExit as error:
                    code = error.code
            self.assertEqual(code, expected)
            if code == 2:
                self.assertFalse(output.getvalue())
                return
            return json.loads(output.getvalue())['groups']

    def test_pair_before_summary(self):
        group, = self.run_cli(extra=['--strict-clocks'], expected=3)
        self.assertEqual([p['delta']['t'] for p in group['pairs']], [10, 1, -1])
        self.assertEqual(group['delta_all_rounds']['t']['median'], 1)
        self.assertEqual(group['delta_all_rounds']['t']['mad'], 2)
        self.assertEqual(group['clock_counts'], dict(missing=1, mismatch=1, within_tolerance=1))
        self.assertEqual(group['pairs'][1]['clock']['mismatch'], ['pstate', 'graphics'])

    def test_separate_clock_keys_and_cases(self):
        timing = TIMING + TIMING.split('\n', 1)[1].replace('a,', 'b,')
        clocks = 's,r,v,p,g,m\n' + ''.join(f'a,{i},{v},P0,120,500\n' for i in range(1, 4) for v in ['A', 'B-x'])
        args = '--clock-case s --clock-keys r v --state-cols p g m'.split()
        first, second = self.run_cli(timing, clocks, args)
        self.assertEqual(first['clock_counts'], {'within_tolerance': 3})
        self.assertEqual(second['clock_counts'], {'missing': 3})
        self.run_cli(TIMING, clocks, args + ['--strict-clocks'])

    def test_unknowns(self):
        self.assertEqual(self.run_cli(clocks=None)[0]['clock_counts'], {'missing': 3})
        group, = self.run_cli(clocks=CLOCK + 'a,3-B-x,P1,100,N/A\n')
        clock = group['pairs'][2]['clock']
        self.assertEqual((clock['status'], clock['missing'], clock['mismatch']), ('missing', ['memory'], ['pstate']))

    def test_errors(self):
        for text in ['', TIMING + 'a,1,A,1\n', TIMING.replace('a,1,A,2\n', ''),
                     TIMING.replace('s,r', 's,s'), TIMING + 'wrong,length\n',
                     *(TIMING.replace(',19', ',' + value) for value in ['nan', 'inf', '-2', '', 'bad'])]:
            with self.subTest(text=text):
                self.run_cli(text, expected=2)
        self.run_cli(clocks=CLOCK + 'a,1-A,P0,100,100\n', expected=2)
        self.run_cli(clocks=CLOCK.replace('105', '0'), expected=2)
        self.run_cli(extra=['--rounds', '1', '2', '3', '4'], expected=2)
        self.run_cli(extra=['--tolerance', 'nan'], expected=2)


if __name__ == '__main__':
    unittest.main()
