import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import xml.etree.ElementTree as XML
import zipfile
from rocket.ork_import import import_ork, read_document, ROUGHNESS, compatibility_text
from rocket.ork_compare import compare_project, export_comparison
from rocket.project import ProjectError, save_project, load_project
from rocket.motor import read_eng, build_motor
from rocket.mass import MassModel

FIXTURES=Path(__file__).parent/'fixtures/ork'


class OrkImportTests(unittest.TestCase):
    def mutate(self, function):
        root,_=read_document(FIXTURES/'baseline.ork');function(root)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'case.ork';path.write_bytes(XML.tostring(root))
            return import_ork(path,motor_directories=[FIXTURES/'baseline'])

    def test_actual_zip_and_xml_fields_and_roundtrip(self):
        for case,shape in [('baseline','conical'),('parabolic','parabolic'),('ellipsoid','ellipsoid')]:
            result=import_ork(FIXTURES/(case+'.ork'),motor_directories=[FIXTURES/case]);p=result['project']
            self.assertIsNotNone(p,compatibility_text(result['report']))
            self.assertEqual(p['body']['nose_shape'],shape)
            self.assertEqual(p['wind']['mode'],'constant');self.assertEqual(p['wind']['shear_exponent'],0.)
            self.assertAlmostEqual(p['recovery']['area_m2']*p['recovery']['drag_coefficient'],.144)
            self.assertEqual(p['motor']['curve'],read_eng(FIXTURES/case/'NebulaFixture.eng')[0]['curve'])
            first=result['reference']['samples'][0];mass=MassModel(p,build_motor(p)).at(first['time_s'])
            self.assertLess(abs(mass.mass_kg/first['mass_kg']-1),.02)
            self.assertLess(abs(mass.cg_m/first['cg_m']-1),.02)
            with tempfile.TemporaryDirectory() as directory:
                target=Path(directory)/'p.json';save_project(p,target);self.assertEqual(load_project(target),p)
        tilted=import_ork(FIXTURES/'tilted_rail.ork',motor_directories=[FIXTURES/'tilted_rail'])['project']
        self.assertAlmostEqual(tilted['launch']['rail_tilt_deg'],5.)
        self.assertAlmostEqual(tilted['launch']['rail_azimuth_deg'],30.)
        self.assertEqual([ROUGHNESS[k]*1e6 for k in ('rough','roughunfinished','unfinished','normal','smooth','optimum','polished','finishpolished','mirror')],[500.,250.,150.,60.,20.,5.,2.,.5,0.])

    def test_unsupported_shapes_stages_mass_and_event_settings_are_explicit(self):
        edits=[lambda r:r.find('.//nosecone/shape').__setattr__('text','ogive'),
               lambda r:r.find('rocket/subcomponents').append(copy.deepcopy(r.find('.//stage'))),
               lambda r:r.find('.//bodytube').remove(r.find('.//bodytube/overridecg')),
               lambda r:r.find('.//ignitionconfiguration/ignitiondelay').__setattr__('text','1'),
               lambda r:XML.SubElement(r.find('.//bodytube'),'overridecd').__setattr__('text','.4'),
               lambda r:r.find('.//bodytube/overridemass').__setattr__('text','-1')]
        for edit in edits:
            with self.subTest(edit=edit):
                result=self.mutate(edit);self.assertIsNone(result['project']);self.assertIn('拒绝',compatibility_text(result['report']))
        contraction=import_ork(FIXTURES/'tail_contraction.ork')
        self.assertIsNone(contraction['project']);self.assertIn('transition',compatibility_text(contraction['report']))

    def test_missing_ambiguous_and_wrong_motors_do_not_silently_substitute(self):
        result=import_ork(FIXTURES/'baseline.ork')
        self.assertEqual(result['motor_request']['designation'],'NebulaFixture');self.assertIsNone(result['project'])
        motor=read_eng(FIXTURES/'baseline/NebulaFixture.eng')[0];motor['manufacturer']='Other'
        result=import_ork(FIXTURES/'baseline.ork',motor_record=motor)
        self.assertIsNone(result['project']);self.assertIn('发动机匹配',compatibility_text(result['report']))
        with tempfile.TemporaryDirectory() as directory:
            for name in ('a.eng','b.eng'): (Path(directory)/name).write_bytes((FIXTURES/'baseline/NebulaFixture.eng').read_bytes())
            self.assertIsNotNone(import_ork(FIXTURES/'baseline.ork',motor_directories=[directory])['motor_request'])

    def test_saved_reference_staleness_truncation_and_bad_time(self):
        result=self.mutate(lambda r:r.find('simulations/simulation').set('status','outdated'))
        self.assertIsNotNone(result['project']);self.assertIsNone(result['reference'])
        with self.assertRaises(ProjectError):compare_project(result['project'])
        def truncate(r):
            branch=r.find('.//databranch')
            for event in branch.findall('event'):
                if event.get('type')=='groundhit':branch.remove(event)
        result=self.mutate(truncate)
        self.assertIsNone(result['reference']['summary']['distance_m'])
        self.assertIsNone(result['reference']['summary']['flight_time_s'])
        def badtime(r):
            point=r.find('.//datapoint');point.text='NaN,'+point.text.split(',',1)[1]
        with self.assertRaises(ProjectError):self.mutate(badtime)

    def test_header_detection_entities_limits_and_duplicate_archives(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'not-a-zip.ork'
            path.write_text('<!DOCTYPE openrocket [<!ENTITY x SYSTEM "file:///etc/passwd">]><openrocket>&x;</openrocket>')
            with self.assertRaises(ProjectError):read_document(path)
            path.write_text('<openrocket/>')
            with patch('rocket.ork_import.MAX_BYTES',4),self.assertRaises(ProjectError):read_document(path)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                with zipfile.ZipFile(path,'w') as archive:
                    archive.writestr('rocket.ork','<openrocket/>');archive.writestr('rocket.ork','<openrocket/>')
            with self.assertRaises(ProjectError):read_document(path)
            with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('rocket.ork','x'*20000)
            with patch('rocket.ork_import.MAX_BYTES',1000),self.assertRaises(ProjectError):read_document(path)

    def test_offline_native_baselines_and_export(self):
        baseline=json.loads((FIXTURES/'baseline-comparison.json').read_text())
        manifest=json.loads((FIXTURES/'manifest.json').read_text())
        expected={r['case']:r for r in baseline['rows']}
        app=json.loads((FIXTURES/'continuous-app.json').read_text())
        for fixture in manifest['fixtures']:
            case=fixture['case'];path=FIXTURES/fixture['file']
            with self.subTest(case=case):
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),fixture['sha256'])
                imported=import_ork(path,motor_directories=[FIXTURES/case])
                self.assertEqual(imported['project'] is not None,fixture['supported'])
                if not fixture['supported']:continue
                result=compare_project(imported['project']);saved=expected[case]
                for row,old in zip(result['metrics'],saved['metrics']):
                    self.assertEqual(row['metric'],old['metric'])
                    self.assertEqual(row['openrocket'],old['openrocket'])
                    previous=app[case]['app'][row['metric']]
                    self.assertAlmostEqual(row['app'],previous,delta=max(1e-6,abs(previous)*1e-5))
                self.assertAlmostEqual(result['altitude_rmse_m'],app[case]['altitude_rmse_m'],delta=1e-4)
                if case=='baseline':
                    with tempfile.TemporaryDirectory() as directory:
                        export_comparison(result,directory)
                        for filename in ('report.html','comparison.json','comparison.png','metrics.csv','overlay.csv'):
                            self.assertGreater((Path(directory)/filename).stat().st_size,0)

