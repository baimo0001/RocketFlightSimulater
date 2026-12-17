import csv
import json
from math import hypot, radians, sin, cos
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import numpy as np


def _row(index, east, north, *, valid=True, status="landed", deployment=None, error=None):
    return {
        "index": index, "valid": valid, "status": status, "east_m": east, "north_m": north,
        "inputs": {
            "wind_speed_m_s": index, "wind_direction_deg": 0,
            "wind_east_m_s": index, "wind_north_m_s": -index,
            "thrust_factor": 1.0, "mass_factor": 1.0, "density_factor": 1.0,
            "tilt_east_deg": 0, "tilt_north_deg": 0,
        },
        "apogee_m": 130.0, "deployment_altitude_m": deployment, "flight_time_s": 29.5,
        "max_mach": 0.15, "error": error,
    }


def _result(*, coordinates=False, rows=None):
    from rocket.dispersion_stats import summarize_trials

    name = '试验区 </script><script>alert(1)</script> & "'
    if rows is None:
        rows = [
            _row(1, 100.0, 0.0, deployment=60.0),
            _row(2, 0.0, 100.0),
            _row(3, None, None, valid=False, status="failed", error="  =A1+A2"),
        ]
    config = {
        "trials": 5, "seed": 234, "latitude_deg": 30.0 if coordinates else None,
        "longitude_deg": 179.9995 if coordinates else None,
        "risk_zones": [{"name": name, "east_m": 100.0, "north_m": 0.0, "radius_m": 15}],
    }
    return {
        "version": "1.3.0", "created_at": "2026-12-07T02:30:00Z",
        "project": {"name": name, "notes": "项目备注 <details>"},
        "config": config, "model": {}, "trials": rows,
        "summary": summarize_trials(rows, config), "requested": config["trials"],
        "completed": len(rows), "cancelled": True, "elapsed_s": 2.7, "workers": 2,
    }


class DispersionStatisticsTests(unittest.TestCase):
    def test_outlying_flagged_landings_remain_in_full_population(self):
        from rocket.dispersion_stats import summarize_trials
        rows=[_row(i, float(i%3), float(i//3)) for i in range(20)]
        rows += [_row(21, 100., 200., valid=False), _row(22, -80., -160., valid=False),
                 _row(23, None, None, valid=False, status='failed', error='solver'),
                 _row(24, 900., 900., valid=False, status='truncated')]
        zone=dict(name='远端区域',east_m=100.,north_m=200.,radius_m=1.)
        summary=summarize_trials(rows,dict(trials=30,risk_zones=[zone]))
        full=summary['all_landings']; selection=summary['selection']
        self.assertEqual(full['count'],22)
        self.assertEqual(full['bounds'],dict(east_min_m=-80.,east_max_m=100.,north_min_m=-160.,north_max_m=200.))
        self.assertAlmostEqual(full['max_distance_m'],hypot(100.,200.))
        self.assertLess(summary['max_distance_m'],full['max_distance_m'])
        self.assertEqual(summary['risks'][0]['hits'],0)
        self.assertEqual((full['risks'][0]['hits'],full['risks'][0]['total']),(1,22))
        self.assertAlmostEqual(selection['valid_fraction_completed'],20/24)
        self.assertAlmostEqual(selection['valid_fraction_landed'],20/22)
        self.assertLess(selection['valid_ellipse_coverage_all_landings'],.95)
        self.assertEqual(full['ellipse']['target'],.95)

    def test_rank_zero_one_and_empty_population_coverage(self):
        from rocket.dispersion_stats import summarize_trials
        config=dict(trials=3,risk_zones=[])
        for rows, expected in (([_row(1,0.,0.),_row(2,10.,0.,valid=False)],.5),
            ([_row(1,0.,0.),_row(2,2.,0.),_row(3,1.,1.,valid=False)],2/3)):
            s=summarize_trials(rows,config)
            self.assertAlmostEqual(s['selection']['valid_ellipse_coverage_all_landings'],expected)
        empty=summarize_trials([],config)
        self.assertIsNone(empty['all_landings']['bounds'])
        self.assertIsNone(empty['selection']['valid_fraction_completed'])
        no_valid=summarize_trials([_row(1,500.,900.,valid=False)],config)
        self.assertIsNone(no_valid['ellipse'])
        self.assertEqual(no_valid['all_landings']['ellipse']['coverage'],1.)
        self.assertEqual(no_valid['selection']['valid_fraction_landed'],0.)

    def test_export_preserves_unrelated_or_user_edited_map_files(self):
        from rocket.dispersion_report import export_dispersion

        with TemporaryDirectory() as directory:
            out = Path(directory)
            custom = '<html>my hand-authored map</html>'
            (out/'map.html').write_text(custom, encoding='utf-8')
            export_dispersion(_result(coordinates=False), out)
            self.assertTrue((out/'map.html').exists())
            self.assertEqual((out/'map.html').read_text(encoding='utf-8'), custom)
            export_dispersion(_result(coordinates=True), out)
            (out/'map.html').write_text(custom, encoding='utf-8')
            export_dispersion(_result(coordinates=False), out)
            self.assertEqual((out/'map.html').read_text(encoding='utf-8'), custom)
            self.assertFalse((out/'landing.geojson').exists())

    def test_reusing_report_directory_does_not_keep_an_old_geographic_snapshot(self):
        from rocket.dispersion_report import export_dispersion

        with TemporaryDirectory() as directory:
            out = Path(directory)
            export_dispersion(_result(coordinates=True), out)
            self.assertTrue((out/'map.html').exists())
            export_dispersion(_result(coordinates=False), out)
            for name in ('map.html', 'landing.geojson', 'landing.kml'):
                self.assertFalse((out/name).exists(), f'Stale geographic export: {name}')

    def test_ellipse_contains_the_empirical_order_statistic(self):
        from rocket.dispersion_stats import summarize_trials

        points = [(n * 1.2 + n % 3, n % 4 - n * 0.2) for n in range(19)] + [(90, 100)]
        rows = [_row(i, east, north) for i, (east, north) in enumerate(points, 1)]
        summary = summarize_trials(rows, {"trials": 20, "risk_zones": []})
        from rocket.dispersion_stats import _ellipse
        # 20 points leave just 16 calibration scores. The split order would
        # exceed 16, so the display must explicitly fall back to description.
        self.assertIsNone(summary["ellipse"]["order"])
        self.assertFalse(summary["ellipse"]["predictive"])
        from rocket.dispersion_stats import prediction_ellipse
        self.assertEqual(prediction_ellipse(points,method="loo")["order"],20)
        ellipse = _ellipse(np.asarray(points))
        self.assertEqual(ellipse["rank"], 2)
        self.assertEqual(ellipse["coverage"], 19 / 20)
        self.assertEqual(ellipse["target"], 0.95)
        self.assertAlmostEqual(summary["radius95_m"], hypot(22.4, -2.4))
        self.assertAlmostEqual(summary["max_distance_m"], hypot(90, 100))
        centered = np.array(points) - [ellipse["center_east_m"], ellipse["center_north_m"]]
        angle = radians(ellipse["angle_deg"])
        projected = centered @ np.array([[cos(angle), -sin(angle)], [sin(angle), cos(angle)]])
        distances = np.linalg.norm(projected / [ellipse["semi_major_m"], ellipse["semi_minor_m"]], axis=1)
        self.assertEqual(int(np.sum(distances <= 1.0 + 1e-12)), 19)
        self.assertAlmostEqual(float(np.sort(distances)[18]), 1.0, places=12)

    def test_coincident_and_collinear_ellipse(self):
        from rocket.dispersion_stats import summarize_trials

        config = {"trials": 4, "risk_zones": []}
        coincident = [_row(i, 0.01, -0.01) for i in range(1, 5)]
        coincident_summary = summarize_trials(coincident, config)
        ellipse = coincident_summary["ellipse"]
        self.assertEqual(ellipse["rank"], 0)
        self.assertEqual(ellipse["semi_major_m"], 0)
        self.assertEqual(ellipse["semi_minor_m"], 0)
        self.assertEqual(ellipse["coverage"], 1)
        self.assertEqual(coincident_summary["center"], {"east_m": 0.01, "north_m": -0.01})

        collinear = [_row(i, i * 3.0, i * 4.0) for i in range(1, 5)]
        ellipse = summarize_trials(collinear, config)["ellipse"]
        self.assertEqual(ellipse["rank"], 1)
        self.assertAlmostEqual(ellipse["semi_major_m"], 7.5)
        self.assertEqual(ellipse["semi_minor_m"], 0)
        self.assertAlmostEqual(ellipse["angle_deg"], 53.13010235415598)
        self.assertEqual(ellipse["coverage"], 1)

    def test_filtering_deployment_risk_and_associations(self):
        from rocket.dispersion_stats import summarize_trials

        rows = [
            _row(1, 1, 9, deployment=20), _row(2, 2, 8),
            _row(3, 3, 7, deployment=30), _row(4, 4, 6, deployment=40),
            _row(5, 1, 9, valid=False, deployment=500),
            _row(6, None, None, valid=False, status="no_liftoff"),
            _row(7, None, None, valid=False, status="failed", error="数值错误"),
        ]
        zone = {"name": "边界", "east_m": 1, "north_m": 10, "radius_m": 1}
        summary = summarize_trials(rows, {"trials": 10, "risk_zones": [zone]})
        self.assertEqual(summary["counts"], {
            "requested": 10, "completed": 7, "valid_landings": 4, "failed": 1,
            "non_landed": 1, "invalid_model": 1, "no_deployment": 1,
        })
        deployment = summary["deployment"]
        self.assertEqual(deployment["count"], 3)
        self.assertEqual(deployment["p50_m"], 30)
        self.assertAlmostEqual(deployment["p05_m"], 21)
        self.assertAlmostEqual(deployment["p95_m"], 39)
        self.assertAlmostEqual(deployment["std_m"], 8.16496580927726)
        risk = summary["risks"][0]
        self.assertEqual(risk["hits"], 1)
        self.assertEqual(risk["total"], 4)
        self.assertEqual(risk["fraction"], 0.25)
        self.assertAlmostEqual(risk["ci95_low"], 0.0455872608)
        self.assertAlmostEqual(risk["ci95_high"], 0.6993581574)
        associations = {item["parameter"]: item for item in summary["sensitivity"]}
        self.assertNotIn("wind_direction_deg", associations)
        self.assertNotIn("wind_speed_m_s", associations)
        self.assertIn(summary["sensitivity"][0]["parameter"], {"wind_east_m_s", "wind_north_m_s"})
        self.assertAlmostEqual(associations["wind_east_m_s"]["east_rho"], 1)
        self.assertAlmostEqual(associations["wind_east_m_s"]["north_rho"], -1)
        self.assertIsNone(associations["mass_factor"]["east_rho"])

    def test_no_valid_landings_has_no_fabricated_statistics(self):
        from rocket.dispersion_stats import summarize_trials

        zone = {"name": "区域", "east_m": 1, "north_m": 10, "radius_m": 1}
        summary = summarize_trials([_row(1, 1.0, 10.0, valid=False)], {"trials": 10, "risk_zones": [zone]})
        for name in ("center", "ellipse", "max_distance_m", "radius95_m", "deployment"):
            self.assertIsNone(summary[name], name)
        self.assertEqual(summary["sensitivity"], [])
        risk = summary["risks"][0]
        self.assertEqual((risk["hits"], risk["total"]), (0, 0))
        for name in ("fraction", "ci95_low", "ci95_high"):
            self.assertIsNone(risk[name], name)
        json.dumps(summary, allow_nan=False)


class DispersionExportTests(unittest.TestCase):
    kinds = ("dispersion_scatter", "dispersion_deployment", "dispersion_sensitivity")

    def test_notice_rates_include_flagged_landings_exclude_failures_and_round_trip(self):
        from rocket.dispersion_report import export_dispersion
        rows = [_row(1,1.,2.), _row(2,2.,3.,valid=False), _row(3,3.,4.),
                _row(4,None,None,status='failed',valid=False,error='solver')]
        for i,r in enumerate(rows):
            r['rail_exit_alpha_deg'] = 12.
            if i == 2:
                continue
            pair = dict(height_warning=bool(i),position_warning=bool(i))
            r['assessment'] = dict(model_valid=not i,launch_flags=[],attitude_mode='B',
                risk=dict(kind='model_sensitivity',pairs=dict(profile=pair,damping=pair)))
        result = _result(rows=rows)
        rates = result['summary'].pop('model_notice_rates')
        self.assertEqual(rates[0]['any'],dict(hits=1,assessed=2,unassessed=1,rate=.5))
        self.assertEqual(rates[1]['band'],'12–<15°')
        # Older results may have only the raw paired comparisons.
        with TemporaryDirectory() as folder:
            export_dispersion(result,folder)
            path = Path(folder)
            html = (path/'report.html').read_text(encoding='utf-8')
            self.assertIn('1/2 (50.0%)',html)
            self.assertIn('12–&lt;15°',html)
            with (path/'model_sensitivity_by_angle.csv').open(encoding='utf-8-sig') as f:
                table = list(csv.DictReader(f))
            self.assertEqual(len(table),10)
            self.assertEqual(table[-1]['comparison'],'any')
            self.assertEqual(table[-1]['assessed'],'2')
            self.assertEqual(table[-1]['unassessed'],'1')
            self.assertEqual(float(table[-1]['notice_rate']),.5)

    def test_report_and_map_keep_flagged_outliers_and_selection_warning(self):
        from rocket.dispersion_report import export_dispersion
        result=_result(coordinates=True,rows=[_row(1,0.,0.),_row(2,2.,1.),_row(3,300.,400.,valid=False)])
        with TemporaryDirectory() as folder:
            out=Path(folder);export_dispersion(result,out)
            report=(out/'report.html').read_text()
            self.assertIn('有效样本比例 66.7%',report)
            self.assertIn('全部数值落点范围',report)
            self.assertIn('条件统计',report)
            features=json.loads((out/'landing.geojson').read_text())['features']
            flagged=[f for f in features if f['properties']['kind']=='diagnostic']
            self.assertEqual(len(flagged),1)
            self.assertFalse(flagged[0]['properties']['valid'])
            self.assertIn('all_bounds',[f['properties']['kind'] for f in features])
            self.assertIn('all_ellipse',[f['properties']['kind'] for f in features])
            self.assertIn('有效样本比例 66.7%',(out/'map.html').read_text())

    def test_figures_show_valid_data_and_render_empty_results(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from rocket.dispersion_report import make_figure

        result = _result()
        scatter = make_figure(result, self.kinds[0])
        axis = scatter.axes[0]
        self.assertEqual(axis.get_aspect(), 1.0)
        offsets = axis.collections[0].get_offsets().tolist()
        self.assertEqual(offsets, [[100.0, 0.0], [0.0, 100.0]])
        self.assertTrue(axis.get_xlabel() and axis.get_ylabel())
        for kind in self.kinds:
            with self.subTest(kind=kind):
                empty = make_figure(_result(rows=[]), kind)
                FigureCanvasAgg(empty).draw()
                self.assertTrue(empty.axes[0].texts)

    def test_offline_exports_and_formula_safe_csv(self):
        from rocket.dispersion_report import export_dispersion

        result = _result()
        with TemporaryDirectory() as folder:
            report = export_dispersion(result, folder)
            self.assertEqual(report, Path(folder) / "report.html")
            content = report.read_text(encoding="utf-8")
            self.assertIn("已取消", content)
            self.assertIn("未完成", content)
            self.assertIn("分母", content)
            self.assertIn("&lt;/script&gt;", content)
            self.assertNotIn("<script>alert(1)</script>", content)
            self.assertEqual(json.loads((report.parent / "result.json").read_text(encoding="utf-8")), result)
            with (report.parent / "trials.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["east_m"], "100.0")
            self.assertEqual(rows[0]["wind_north_m_s"], "-1")
            self.assertEqual(rows[2]["error"], "'  =A1+A2")
            self.assertFalse((report.parent / "map.html").exists())
            for kind in self.kinds:
                self.assertTrue((report.parent / f"{kind}.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertEqual(ElementTree.parse(report.parent / f"{kind}.svg").getroot().tag,
                                 "{http://www.w3.org/2000/svg}svg")

    def test_geographic_directions_and_safe_embedded_geometry(self):
        from rocket.dispersion_report import export_dispersion

        with TemporaryDirectory() as folder:
            export_dispersion(_result(coordinates=True), folder)
            geojson = json.loads((Path(folder) / "landing.geojson").read_text(encoding="utf-8"))
            self.assertEqual(geojson["type"], "FeatureCollection")
            landings = [feature for feature in geojson["features"]
                        if feature["properties"]["kind"] == "landing"]
            self.assertEqual(len(landings), 2)
            east, north = [feature["geometry"]["coordinates"] for feature in landings]
            self.assertAlmostEqual(east[0], -179.99946155, places=7)
            self.assertAlmostEqual(east[1], 30.0, places=7)
            self.assertAlmostEqual(north[0], 179.9995, places=7)
            self.assertAlmostEqual(north[1], 30.00089932, places=7)
            ellipse = next(feature["geometry"] for feature in geojson["features"]
                           if feature["properties"]["kind"] == "ellipse")
            self.assertEqual(ellipse["type"], "MultiLineString")
            for segment in ellipse["coordinates"]:
                for start, end in zip(segment, segment[1:]):
                    self.assertLess(abs(end[0] - start[0]), 180)
            kml = ElementTree.parse(Path(folder) / "landing.kml")
            names = [node.text for node in kml.findall(".//{http://www.opengis.net/kml/2.2}name")]
            self.assertIn(_result()["project"]["name"], names)
            map_html = (Path(folder) / "map.html").read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", map_html)
            data = map_html.split('<script id="map-data" type="application/json">', 1)[1].split("</script>", 1)[0]
            self.assertEqual(json.loads(data), geojson)

    def test_nonfinite_export_is_rejected_before_writing_files(self):
        from rocket.dispersion_report import export_dispersion

        result = _result()
        result["elapsed_s"] = float("nan")
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                export_dispersion(result, folder)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_large_finite_risk_circle_does_not_break_geographic_export(self):
        from rocket.dispersion_report import export_dispersion
        from rocket.dispersion_stats import summarize_trials

        result = _result(coordinates=True)
        result["config"]["risk_zones"][0].update(east_m=1e308, radius_m=1e308)
        result["summary"] = summarize_trials(result["trials"], result["config"])
        with TemporaryDirectory() as folder:
            export_dispersion(result, folder)
            geojson = json.loads((Path(folder) / "landing.geojson").read_text(encoding="utf-8"))
            risk = next(feature for feature in geojson["features"] if feature["properties"]["kind"] == "risk")
            self.assertEqual(risk["properties"]["radius_m"], 1e308)
            json.dumps(geojson, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
