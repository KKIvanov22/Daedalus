from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


TOOLS=Path(__file__).resolve().parents[1]/"tools"
spec=importlib.util.spec_from_file_location("python_dependency_policy",TOOLS/"python_dependency_policy.py")
policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)


class PythonDependencyAuditTests(unittest.TestCase):
    def test_real_inventory_does_not_expose_parent_configuration_or_secrets(self):
        environment={key:value for key,value in os.environ.items() if key.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP"}}
        environment.update(DATABASE_URL="audit-sentinel",GEMINI_API_KEY="audit-sentinel",JWT_SECRET_KEY="audit-sentinel")
        completed=subprocess.run([sys.executable,str(TOOLS/"python_dependency_inventory.py")],env=environment,capture_output=True,text=True,timeout=20)
        self.assertEqual(completed.returncode,0,completed.stderr)
        value=json.loads(completed.stdout)
        self.assertEqual(value["schema"],"python_runtime_inventory/1")
        self.assertNotIn("audit-sentinel",completed.stdout)
        self.assertEqual(set(value["marker_environment"]),policy.MARKER_KEYS)

    def test_duplicate_canonical_distribution_names_are_not_silently_merged(self):
        source=importlib.util.spec_from_file_location("python_dependency_inventory",TOOLS/"python_dependency_inventory.py")
        helper=importlib.util.module_from_spec(source);source.loader.exec_module(helper)
        class Distribution:
            version="1.0"
            def __init__(self,name):self.metadata={"Name":name}
            def read_text(self,name):return None
        with patch.object(helper.importlib.metadata,"distributions",return_value=[Distribution("same_name"),Distribution("same-name")]):
            with self.assertRaises(ValueError):helper.inventory()

    def environment(self):
        return {"implementation_name":"cpython","implementation_version":"3.11.18","os_name":"posix","platform_machine":"x86_64","platform_release":"test","platform_system":"Linux","platform_version":"test","python_full_version":"3.11.18","platform_python_implementation":"CPython","python_version":"3.11","sys_platform":"linux"}

    def export(self):
        return 'numpy==2.4.6 ; python_full_version < "3.12" \\\n    --hash=sha256:'+"1"*64+'\nnumpy==2.5.4 ; python_full_version >= "3.12" \\\n    --hash=sha256:'+"2"*64+'\nuvloop==0.22.1 ; sys_platform != "win32" \\\n    --hash=sha256:'+"3"*64+'\n'

    def inventory(self):
        return {"schema":"python_runtime_inventory/1","marker_environment":self.environment(),"project_files_sha256":self.project_files(),"packages":[
            {"name":"server","version":"0.1.0","editable":True,"local_source":True,"direct_source":True},
            {"name":"numpy","version":"2.4.6","editable":False,"local_source":False,"direct_source":False},
            {"name":"uvloop","version":"0.22.1","editable":False,"local_source":False,"direct_source":False}]}

    def project_files(self):return {"pyproject.toml":"a"*64,"uv.lock":"b"*64}

    def test_remote_linux_markers_select_exact_versions_independently_of_host(self):
        selected,local=policy.bind_inventory(self.inventory(),self.export(),{"name":"server","version":"0.1.0"},self.project_files())
        self.assertEqual(set(selected),{"numpy","uvloop"});self.assertEqual(selected["numpy"]["version"],"2.4.6")
        exported=policy.hashed_requirements(selected)
        self.assertEqual(policy.selected_requirements(exported,self.environment()),selected)
        environment={**self.environment(),"python_full_version":"3.12.8","python_version":"3.12","sys_platform":"win32"}
        selected=policy.selected_requirements(self.export(),environment)
        self.assertEqual(set(selected),{"numpy"});self.assertEqual(selected["numpy"]["version"],"2.5.4")

    def test_missing_duplicate_extra_changed_or_direct_source_dependencies_fail_closed(self):
        original=self.inventory();project={"name":"server","version":"0.1.0"}
        variants=[]
        for field,value in [("version","2.5.4"),("editable",True),("direct_source",True),("name","other")]:
            variant=deepcopy(original);variant["packages"][1][field]=value;variants.append(variant)
        for items in [original["packages"][:-1],original["packages"]+[original["packages"][1]],original["packages"][1:]]:variants.append({**original,"packages":items})
        for value in variants:
            with self.subTest(value=value),self.assertRaises(ValueError):policy.bind_inventory(value,self.export(),project,self.project_files())
        with self.assertRaises(ValueError):policy.selected_requirements(self.export(),{"sys_platform":"linux"})

    def test_manual_runtime_package_patch_cannot_hide_an_old_deployed_lock(self):
        value=self.inventory();value["project_files_sha256"]["uv.lock"]="c"*64
        with self.assertRaises(ValueError):policy.bind_inventory(value,self.export(),{"name":"server","version":"0.1.0"},self.project_files())

    def test_unhashed_unpinned_ambiguous_or_truncated_exports_are_refused(self):
        for text in ['numpy==2.4.6\n','numpy>=2 --hash=sha256:'+'1'*64,'numpy==2.4.6 \\',self.export().replace('2.5.4 ; python_full_version >= "3.12"','2.5.4')]:
            with self.subTest(text=text),self.assertRaises(ValueError):policy.selected_requirements(text,self.environment())

    def test_partial_skipped_forged_or_failed_scans_cannot_be_clean_reports(self):
        expected=policy.selected_requirements(self.export(),self.environment())
        clean={"dependencies":[{"name":name,"version":item["version"],"vulns":[]} for name,item in expected.items()],"fixes":[]}
        self.assertTrue(policy.audit_outcome(clean,expected,0)["passed"])
        for variant,code in [({**clean,"dependencies":clean["dependencies"][:1]},0),(clean,1),({**clean,"fixes":[{}]},0)]:
            with self.assertRaises(ValueError):policy.audit_outcome(variant,expected,code)
        skipped=deepcopy(clean);skipped["dependencies"][0]["skip_reason"]="Unavailable"
        with self.assertRaises(ValueError):policy.audit_outcome(skipped,expected,0)
        vulnerable=deepcopy(clean);vulnerable["dependencies"][0]["vulns"]=[{"id":"CVE-test","aliases":[],"fix_versions":["2.9.2"]}]
        self.assertFalse(policy.audit_outcome(vulnerable,expected,1)["passed"])
        with self.assertRaises(ValueError):policy.audit_outcome(vulnerable,expected,0)

    def test_missing_runtimes_and_unscanned_lock_drift_never_become_complete_coverage(self):
        targets=[("api","one"),("worker","two")]
        entries=[{"service":service,"container_id":identifier,"audit_status":"passed"} for service,identifier in targets]
        self.assertEqual(policy.runtime_coverage(targets,entries,discovery_complete=True),(True,True))
        for selected,rows,discovered in [([],[],True),(targets,entries[:1],True),(targets,[entries[0],entries[0]],True),(targets,entries,False)]:
            self.assertEqual(policy.runtime_coverage(selected,rows,discovery_complete=discovered),(False,False))
        entries[-1]["audit_status"]="not_audited_due_to_lock_mismatch"
        self.assertEqual(policy.runtime_coverage(targets,entries,discovery_complete=True),(True,False))
