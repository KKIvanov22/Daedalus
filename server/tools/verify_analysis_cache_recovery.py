"""Delete/corrupt only owned QA artifacts to verify cache recovery against S3."""
import argparse
import json
import time
import uuid

from server.database import SessionLocal
from server.models import AnalysisArtifact, AnalysisJob
from server.services.object_storage import S3ObjectStorage
from analysis_qa import Api, create_fixture, submission


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    api = Api(args.base_url)
    owner = api.register()
    fixture = create_fixture(api, owner)

    def wait(job):
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            result = api.request("/assistant/analyses/"+job["job_id"], token=owner)
            if result["status"] not in {"pending", "running"}:
                assert result["status"] == "completed", (result["status"], result["error_code"])
                return result
            time.sleep(1)
        raise AssertionError("Analysis did not complete")

    def run():
        return wait(api.request(f"/assistant/boards/{fixture['board_id']}/analyses", submission(fixture, {"kind": "op"}), owner, 202))

    def archived(job):
        deadline = time.monotonic()+180
        while time.monotonic() < deadline:
            with SessionLocal() as db:
                row = db.get(AnalysisJob, uuid.UUID(job["job_id"]))
                artifact = db.get(AnalysisArtifact, row.artifact_id)
                assert str(artifact.project_id) == fixture["project_id"]
                assert artifact.object_key.startswith(f"projects/{fixture['project_id']}/boards/{fixture['board_id']}/analyses/")
                if artifact.storage_status == "uploaded" and artifact.pending_payload is None:
                    return artifact.artifact_id, artifact.object_key, artifact.size_bytes
            time.sleep(2)
        raise AssertionError("Private artifact archival did not finish")

    first = run()
    cached = run()
    assert cached["cache_hit"]
    artifact_id, key, size = archived(first)
    storage = S3ObjectStorage()
    storage.delete_object(key=key)
    api.request("/assistant/analyses/"+first["job_id"]+"/artifact", token=owner, expected=410)
    for previous in (first, cached):
        assert not api.request("/assistant/analyses/"+previous["job_id"], token=owner)["artifact_available"]
    regenerated = run()
    assert not regenerated["cache_hit"] and regenerated["compute_milliseconds"] > 0
    next_id, key, size = archived(regenerated)
    assert next_id != artifact_id
    # Preserve length so the checksum, not only a size check, catches corruption.
    storage.put(key=key, body=b"x"*size, content_type="application/gzip")
    api.request("/assistant/analyses/"+regenerated["job_id"]+"/artifact", token=owner, expected=409)
    assert not api.request("/assistant/analyses/"+regenerated["job_id"], token=owner)["artifact_available"]
    final = run()
    assert not final["cache_hit"] and final["compute_milliseconds"] > 0
    assert final["artifact_available"]
    result = next(row for row in final["summary"]["signals"] if row["id"] == fixture["nets"]["OUT"])
    assert abs(result["summary"]["last"]-5) < 1e-10
    print(json.dumps({"status": "passed", "board_id": fixture["board_id"], "final_job_id": final["job_id"], "checks": ["actual private S3 archival", "shared-cache missing-object invalidation", "checksum corruption rejection", "real solver regeneration"]}, indent=2))


if __name__ == "__main__":
    main()
