import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'uniquify-module-names.py'
SUFFIX = '_Model_UNIQUIFIED'


def instance(module, name, *children):
    return {'instance_name': name, 'module_name': module, 'instances': list(children)}


class UniquifyModuleNamesTest(unittest.TestCase):
    def run_fixture(self, depth):
        def shared(name):
            return instance('Shared', name, instance('Leaf', 'leaf'))

        dut = instance('DUT', 'dut', shared('dut_shared'))
        sources = {
            'DUT': '  Shared dut_shared();\n',
            'Shared': '  Leaf leaf();\n',
            'Leaf': '',
        }
        late = shared('late')
        for i in reversed(range(depth)):
            name = f'Bridge{i}'
            sources[name] = f"  {late['module_name']} {late['instance_name']}();\n"
            late = instance(name, f'bridge{i}', late)
        sources['Model'] = f"  DUT dut();\n  Shared early();\n  {late['module_name']} {late['instance_name']}();\n"
        model = instance('Model', 'model', dut, shared('early'), late)

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for module, body in sources.items():
                (directory / f'{module}.sv').write_text(f'module {module};\n{body}endmodule\n')
            (directory / 'top.json').write_text(json.dumps(dut))
            (directory / 'model.json').write_text(json.dumps(model))
            (directory / 'all.f').write_text(''.join(f'{module}.sv\n' for module in sources))
            (directory / 'bb.f').touch()
            subprocess.run([
                sys.executable, str(SCRIPT),
                '--model-hier-json', str(directory / 'model.json'),
                '--top-hier-json', str(directory / 'top.json'),
                '--in-all-filelist', str(directory / 'all.f'),
                '--in-bb-filelist', str(directory / 'bb.f'),
                '--dut', 'DUT', '--model', 'Model',
                '--out-dut-filelist', str(directory / 'dut.f'),
                '--out-model-filelist', str(directory / 'model.f'),
                '--out-model-hier-json', str(directory / 'out.json'),
                '--target-dir', str(directory), '--gcpath', str(directory),
            ], check=True, capture_output=True, text=True)

            # Every model instance must use the same rewritten definition,
            # and the DUT's original source must remain unchanged.
            self.assertEqual((directory / 'Shared.sv').read_text(),
                             'module Shared;\n  Leaf leaf();\nendmodule\n')
            self.assertEqual((directory / f'Shared{SUFFIX}.sv').read_text(),
                             f'module Shared{SUFFIX};\n  Leaf{SUFFIX} leaf();\nendmodule\n')
            self.assertIn(f'Shared{SUFFIX} early()', (directory / 'Model.sv').read_text())
            last_parent = f'Bridge{depth - 1}' if depth else 'Model'
            self.assertIn(f'Shared{SUFFIX} late()', (directory / f'{last_parent}.sv').read_text())
            hierarchy = json.loads((directory / 'out.json').read_text())
            self.assertEqual(hierarchy['instances'][0], dut)
            for shared_node in (hierarchy['instances'][1], hierarchy['instances'][2]):
                while shared_node['module_name'].startswith('Bridge'):
                    shared_node = shared_node['instances'][0]
                self.assertEqual(shared_node['module_name'], f'Shared{SUFFIX}')
                self.assertEqual(shared_node['instances'][0]['module_name'], f'Leaf{SUFFIX}')
            model_files = (directory / 'model.f').read_text().splitlines()
            self.assertEqual(model_files.count(str(directory / f'Shared{SUFFIX}.sv')), 1)
            self.assertEqual(model_files.count(str(directory / f'Leaf{SUFFIX}.sv')), 1)

    def test_shared_instances_at_same_depth(self):
        self.run_fixture(0)

    def test_shared_instances_at_different_depths(self):
        for depth in (1, 2, 4):
            with self.subTest(depth=depth):
                self.run_fixture(depth)


if __name__ == '__main__':
    unittest.main()
