"""Real owned catalog lifecycle, SQL fault controls and optional browser gateway.

Only newly registered QA accounts/projects are mutated. All claims come from
an explicitly supplied case and actual retained publisher PDF/page records.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import time
from unittest.mock import patch
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, event, func, select, text, update
from sqlalchemy.exc import DBAPIError

from analysis_qa import Api
from spec_qa import compile_identity_variant, compile_review_case
from server.assistant.catalog_config import CatalogSettings, WITHDRAWAL_RESERVED_BYTES
from server.assistant.catalog_store import CatalogStore
from server.assistant.catalog_review_check import ReviewCheckRequest, check_review
from server.assistant.spec_models import CreateSpecReview, PartIdentity, ReviewContent, SpecRevision, WithdrawSpecReview, stable_digest
from server.assistant.catalog_lookup import SpecLookupRequest, lookup_specs
from server.database import SessionLocal
from server.models import ComponentCatalogDailyUsage, ComponentCatalogPart, ComponentSpecRevision, ComponentSpecSource, ComponentSpecClaim, DatasheetJob, DatasheetParseJob, Project


def browser_check(root, fixture, *, library=False, authoring=False, lookup=False, tools=False, compare=False, optimize=False, recovery=False, session_boundary=False):
    from browser_qa import run_browser
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMFILES(X86)"}
    environment = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    name = "session-boundary" if session_boundary else "catalog-recovery" if recovery else "catalog-optimization" if optimize else "catalog-compare" if compare else "catalog-tools" if tools else "catalog-lookup" if lookup else "catalog-authoring" if authoring else "catalog-library" if library else "catalog"
    report = root/f"client/test-results/{name}-report.json"
    environment.update({"PCB_E2E_SESSION_BOUNDARY" if session_boundary else "PCB_E2E_CATALOG_RECOVERY" if recovery else "PCB_E2E_CATALOG_OPTIMIZE" if optimize else "PCB_E2E_CATALOG_COMPARE" if compare else "PCB_E2E_CATALOG_TOOLS" if tools else "PCB_E2E_CATALOG_LOOKUP" if lookup else "PCB_E2E_CATALOG_AUTHORING" if authoring else "PCB_E2E_CATALOG_LIBRARY" if library else "PCB_E2E_CATALOG": json.dumps(fixture), "PLAYWRIGHT_JSON_OUTPUT_NAME": str(report), "PCB_E2E_BROWSER_CHANNEL": "bundled"})
    node = shutil.which("node")
    assert node, "Node and Chrome are required for browser verification"
    run_browser([node, "node_modules/@playwright/test/cli.js", "test", f"e2e/assistant-{name}.spec.ts", "--workers=1", f"--output=test-results/{name}-runtime", "--reporter=line,json"], cwd=root/"client", env=environment, timeout=360 if authoring else 210)
    data = json.loads(report.read_bytes())
    for suite in data["suites"]:
        for spec in suite["specs"]:
            for case in spec["tests"]:
                for result in case["results"]:
                    for attachment in result.get("attachments", []):
                        if attachment["name"] == ("session-boundary" if session_boundary else "catalog-recovery" if recovery else "catalog-optimization" if optimize else "catalog-compare" if compare else "catalog-tools" if tools else "catalog-lookup" if lookup else "catalog-authoring" if authoring else "catalog-library" if library else "catalog-gateway"):
                            return json.loads(base64.b64decode(attachment["body"])) if attachment.get("body") else json.loads(Path(attachment["path"]).read_bytes())
    raise AssertionError("Browser did not attach its actual catalog verification identity")


def sql_failure(action, *, code="23514", message=None, constraint=None):
    with SessionLocal() as db:
        try:
            action(db); db.commit()
        except DBAPIError as error:
            assert (getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None)) == code
            if message:
                assert error.orig.diag.message_primary == message
            if constraint:
                assert error.orig.diag.constraint_name == constraint
            db.rollback()
        else:
            raise AssertionError("Expected SQL integrity control was accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--alternate-mpn", required=True, help="Explicit alternate orderable MPN in the supplied identity/package source row")
    browser_mode = parser.add_mutually_exclusive_group()
    browser_mode.add_argument("--browser", action="store_true")
    browser_mode.add_argument("--browser-library", action="store_true")
    browser_mode.add_argument("--browser-lookup", action="store_true")
    browser_mode.add_argument("--browser-session-boundary",action="store_true",help="Actual two-account cross-tab source/recovery view invalidation and login/logout workflow")
    browser_mode.add_argument("--browser-recovery-only",action="store_true",help="Fresh actual source-backed catalog submission reload and lifecycle controls")
    browser_mode.add_argument("--browser-compare-only",action="store_true",help="Fresh actual source-bound comparison, head/history guards and production browser workflow")
    browser_mode.add_argument("--browser-optimize-only",action="store_true",help="Fresh real source-bound multi-case optimizer API, tool and production browser abstention workflow")
    browser_mode.add_argument("--model-optimization-only",action="store_true",help="One actual configured-provider optimizer tool turn; no provider fallback or answer substitution")
    browser_mode.add_argument("--browser-catalog-tools",action="store_true",help="Real read-only catalog traces on a cancelled turn and browser pin navigation; no inference")
    browser_mode.add_argument("--model-catalog",action="store_true",help="One actual configured model turn using owned lookup/search evidence; no provider fallback")
    browser_mode.add_argument("--browser-lookup-only", action="store_true", help="Fresh real source/catalog/lookup/search browser workflow without repeating the separate native catalog fault matrix")
    browser_mode.add_argument("--browser-authoring", action="store_true")
    browser_mode.add_argument("--browser-authoring-only", action="store_true", help="Fresh real source/archive/parser/form workflow without repeating the separate native catalog fault matrix")
    args = parser.parse_args()
    assert args.case.stat().st_size <= 131072
    case = json.loads(args.case.read_bytes())
    if args.browser_compare_only or args.model_catalog or args.browser_catalog_tools:
        assert case.get("comparison_review"),"Supply an explicit second comparison review; no attribute inheritance"
    case["review_note"] = "Explicit catalog lifecycle QA; only the fields supplied by the opt-in source case were reviewed. No engineering certification or board applicability."
    api = Api()
    name, password = "parse_qa_catalog_"+uuid.uuid4().hex[:12], secrets.token_urlsafe(32)
    email = name+"@example.com"
    owner = api.request("/auth/register", {"username": name, "email": email, "password": password, "display_name": "Catalog lifecycle QA"}, expected=201)["access_token"]
    uid = uuid.UUID(api.request("/auth/me", token=owner)["user_id"])

    def source_fixture(existing=None):
        project = {"project_id": existing[0]} if existing else api.request("/projects", {"name": "Owned catalog lifecycle QA"}, owner, 201)
        board = {"board_id": existing[1]} if existing else api.request(f"/projects/{project['project_id']}/boards", {"name": "Source-backed catalog QA", "width_nm": 60000000, "height_nm": 40000000}, owner, 201)
        document = api.request(f"/assistant/boards/{board['board_id']}/documents", {"client_request_id": str(uuid.uuid4()), "source_id": args.source_id, "url": args.url}, owner, 202)
        deadline = time.monotonic()+180
        while time.monotonic() < deadline:
            document = api.request(f"/assistant/documents/{document['document_id']}", token=owner)
            assert document["status"] not in {"failed", "cancelled"}, document["error_code"]
            if document["status"] == "completed" and document["storage_status"] == "uploaded":
                break
            time.sleep(1)
        assert document["status"] == "completed" and document["storage_status"] == "uploaded"
        parsed = api.request(f"/assistant/documents/{document['document_id']}/parses", {"client_request_id": str(uuid.uuid4()), "pages": None}, owner, 202)
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            parsed = api.request(f"/assistant/document-parses/{parsed['parse_id']}", token=owner)
            if parsed["status"] not in {"pending", "running"}:
                break
            time.sleep(1)
        assert parsed["status"] == "completed", parsed["error_code"]
        with SessionLocal() as db:
            job = db.get(DatasheetParseJob, uuid.UUID(parsed["parse_id"]))
            assert db.get(DatasheetJob, job.document_id).pending_payload is None
            content, _ = compile_review_case(db, job, case)
        return project["project_id"], board["board_id"], document["document_id"], parsed["parse_id"], content

    def authoring_fixture():
        project, board, document, parsed, values = source_fixture()
        _, _, extra_document, extra_parse, extra_values = source_fixture(existing=(project,board))
        return {"project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"part_id":"","content":values.model_dump(mode="json"),
            "second_document_id":extra_document,"second_parse_id":extra_parse,"second_content":extra_values.model_dump(mode="json"),"email":email,"password":password}

    def package_label_review(values):
        variant = values.model_dump(mode="json")
        variant["identity"]["package"] = case["lookup_package_label"]
        variant["attributes"] = []
        variant["missing"] = [{"key":key,"reason":"not_reviewed","note":"Explicit exact publisher package-code-label ambiguity control; no attribute values were inherited."} for key in sorted({item.key for item in [*values.attributes,*values.missing]})]
        variant["review_note"] = "Explicit exact-label ambiguity QA using the publisher's package code. No package equivalence or distinct physical product is inferred; only identity evidence was reviewed."
        return ReviewContent.model_validate(variant)

    if args.browser_lookup_only or args.browser_catalog_tools or args.model_catalog or args.browser_compare_only or args.browser_optimize_only or args.model_optimization_only or args.browser_recovery_only or args.browser_session_boundary:
        project, board, document, parsed, values = source_fixture()
        path = f"/assistant/boards/{board}/catalog/reviews"
        def publish(values):
            return api.request(path,CreateSpecReview(client_request_id=uuid.uuid4(),expected_revision_id=None,content=values).model_dump(mode="json"),owner,201)
        first = publish(values)
        if args.browser_session_boundary:
            private_note="Explicit unsubmitted session-boundary review QA "+uuid.uuid4().hex
            pending=api.request(f"/assistant/boards/{board}/catalog/submissions",{"kind":"review","body":{"client_request_id":str(uuid.uuid4()),"expected_revision_id":first["revision"]["revision_id"],"content":{**values.model_dump(mode="json"),"review_note":private_note}}},owner,201)
            alternate_name="boundary_qa_"+uuid.uuid4().hex[:12]
            alternate_password=secrets.token_urlsafe(32)
            alternate_email=alternate_name+"@example.com"
            alternate_token=api.request("/auth/register",{"username":alternate_name,"email":alternate_email,"password":alternate_password,"display_name":"Other account boundary QA"},expected=201)["access_token"]
            alternate_project=api.request("/projects",{"name":"Other account isolated workspace "+uuid.uuid4().hex[:8]},alternate_token,201)
            fixture={"project_id":project,"board_id":board,"part_id":first["part"]["part_id"],"pending_id":pending["client_request_id"],"pending_sha256":pending["payload_sha256"],"private_note":private_note,"email":email,"password":password,"alternate_email":alternate_email,"alternate_password":alternate_password,"alternate_project_id":alternate_project["project_id"],"alternate_project_name":alternate_project["name"]}
            result=browser_check(Path(__file__).resolve().parents[2],fixture,session_boundary=True)
            print(json.dumps({"verification":"passed","project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"browser":result,"inference_used":False},indent=2))
            return
        if args.browser_recovery_only:
            from catalog_recovery_qa import verify
            fixture={"project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"part_id":first["part"]["part_id"],"content":values.model_dump(mode="json"),"email":email,"password":password}
            native=verify(api,owner,fixture)
            result=browser_check(Path(__file__).resolve().parents[2],{**fixture,**native},recovery=True)
            print(json.dumps({"verification":"passed","project_id":project,"board_id":board,"native":native,"browser":result,"inference_used":False},indent=2))
            return
        with SessionLocal() as db:
            alternate_values, _ = compile_identity_variant(db,db.get(DatasheetParseJob,uuid.UUID(parsed)),case,args.alternate_mpn)
        alternate = publish(alternate_values)
        if args.browser_compare_only or args.model_catalog or args.browser_catalog_tools:
            with SessionLocal() as db:
                comparison_values,_=compile_review_case(db,db.get(DatasheetParseJob,uuid.UUID(parsed)),{**case,**case["comparison_review"]})
            labelled=publish(comparison_values)
        else:
            labelled = publish(package_label_review(values))
        fixture={"project_id":project,"board_id":board,"document_id":document,"part_id":first["part"]["part_id"],"variant_part_id":labelled["part"]["part_id"],"content":values.model_dump(mode="json"),"quantity":case["lookup_quantity_case"],"text_case":case.get("lookup_text_case"),"email":email,"password":password}
        if args.model_catalog or args.browser_catalog_tools:
            fixture["comparison_candidates"]=[{"part_id":item["part"]["part_id"],"revision_id":item["revision"]["revision_id"],"expected_head_revision_id":item["revision"]["revision_id"]} for item in [first,labelled]]
            fixture["comparison_identity"]=comparison_values.identity.model_dump(mode="json")
        if args.browser_compare_only:
            from catalog_comparison_qa import verify
            fixture["comparison_part_id"]=labelled["part"]["part_id"]
            native=verify(api,owner,fixture)
            result=browser_check(Path(__file__).resolve().parents[2],{**fixture,**native},compare=True)
            print(json.dumps({"verification":"passed","project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"native":native,"browser":result,"inference_used":False},indent=2))
            return
        if args.browser_optimize_only:
            from catalog_optimization_qa import verify
            native=verify(api,owner,fixture)
            result=browser_check(Path(__file__).resolve().parents[2],{**fixture,**native},optimize=True)
            print(json.dumps({"verification":"passed","project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"native":native,"browser":result,"inference_used":False},indent=2))
            return
        if args.model_optimization_only:
            from catalog_optimization_qa import model_turn,verify
            native=verify(api,owner,fixture)
            provider=model_turn(api,owner,fixture)
            print(json.dumps({"project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"native":native,"provider":provider,"inference_used":provider["inference_used"]},indent=2))
            return
        if args.browser_catalog_tools or args.model_catalog:
            from catalog_tool_qa import native_evidence,model_turn
            result=native_evidence(api,owner,fixture,browser_check) if args.browser_catalog_tools else model_turn(api,owner,fixture,browser_check)
            print(json.dumps({"project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"part_id":first["part"]["part_id"],**result},indent=2))
            if result["verification"] != "passed":raise SystemExit(2)
            return
        result=browser_check(Path(__file__).resolve().parents[2],fixture,lookup=True)
        lookup_path=f"/assistant/boards/{board}/catalog/lookup"
        current=api.request(lookup_path,{"selector":{"kind":"part","part_id":first["part"]["part_id"]}},owner)
        historical=api.request(lookup_path,{"selector":{"kind":"part","part_id":first["part"]["part_id"],"revision_id":first["revision"]["revision_id"]}},owner)
        assert current["status"] == "withdrawn" and not current["attributes"] and current["provenance"] is None
        assert historical["status"] == "matched" and not historical["is_current"] and historical["record"]["sha256"] == first["revision"]["record_sha256"] and historical["current_head"]["state"] == "withdrawn"
        print(json.dumps({"verification":"passed","native_catalog_fault_matrix":"not_repeated","project_id":project,"board_id":board,"document_id":document,"parse_id":parsed,"part_id":first["part"]["part_id"],"alternate_part_id":alternate["part"]["part_id"],"browser":result,"current_withdrawal_and_historical_pin":"passed","inference_used":False},indent=2))
        return

    if args.browser_authoring_only:
        result = browser_check(Path(__file__).resolve().parents[2], authoring_fixture(), authoring=True)
        print(json.dumps({"verification":"passed","native_catalog_fault_matrix":"not_repeated","browser":result,"inference_used":False},indent=2))
        return

    foreign = api.register()
    project_id, board_id, document_id, parse_id, content = source_fixture()
    second_project, second_board, second_document, second_parse, second_content = source_fixture()
    path = f"/assistant/boards/{board_id}/catalog/reviews"

    # The authoring preflight binds real archived source/page proofs but must
    # not publish, reserve capacity, lock parents or accept unchecked authority.
    draft = {"expected_revision_id": None, "content": content.model_dump(mode="json")}
    check_path = path+"/check"
    options_path = f"/assistant/boards/{board_id}/catalog/review-options"
    options = api.request(options_path, token=owner)
    assert options["schema"] == "component_spec_form/1" and options["project_id"] == project_id
    assert options["units_version"] == "catalog_units/2"
    assert options["rating_bounds"]["typical"] == ["typical"]
    assert next(unit for unit in options["units"] if unit["unit"] == "degC")["offset"] == "273.15"
    api.request(options_path, token=foreign, expected=404)
    api.request(check_path, draft, foreign, expected=404)
    api.request(check_path, draft, expected=401)
    api.request(check_path, {**draft, "padding": "x"*131072}, owner, expected=413)
    checked = api.request(check_path, draft, owner)
    assert checked["valid"] and checked["publication"] == "not_created" and checked["admission_checked"] is False
    assert checked["current_head"] is None and checked["issues"] == []
    assert checked["content_sha256"] == stable_digest(draft["content"])
    unchecked = api.request(check_path, {**draft, "content": {**draft["content"], "source_reviewed": False}}, owner)
    assert not unchecked["valid"] and any(issue["path"] == ["source_reviewed"] for issue in unchecked["issues"])
    altered_content = content.model_dump(mode="json")
    altered_content["identity_evidence"][0]["location"]["text_sha256"] = "0"*64
    altered = api.request(check_path, {**draft, "content": altered_content}, owner)
    assert not altered["valid"] and altered["issues"][0]["code"] == "spec_citation_text_mismatch"
    other_project = api.request(f"/assistant/boards/{second_board}/catalog/reviews/check", draft, owner)
    assert not other_project["valid"] and other_project["issues"][0]["code"] == "spec_source_not_found"
    with SessionLocal() as db:
        connection = db.connection()
        statements = []
        def observe(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)
        event.listen(connection, "before_cursor_execute", observe)
        try:
            native = check_review(CatalogStore(db), uuid.UUID(board_id), uid, ReviewCheckRequest(**draft))
        finally:
            event.remove(connection, "before_cursor_execute", observe)
        assert native.valid and native.content_sha256 == checked["content_sha256"]
        assert statements and all(statement.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in statement.upper() for statement in statements)
        assert db.scalar(select(func.count()).select_from(ComponentCatalogPart).where(ComponentCatalogPart.owner_user_id == uid)) == 0
        assert db.scalar(select(func.count()).select_from(ComponentSpecRevision).where(ComponentSpecRevision.owner_user_id == uid)) == 0
        assert db.scalar(select(func.count()).select_from(ComponentCatalogDailyUsage).where(ComponentCatalogDailyUsage.scope == "user", ComponentCatalogDailyUsage.scope_id == uid)) == 0

    def request(expected=None, values=content):
        return CreateSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=expected, content=values)

    def submit(body, expected=201, token=owner, target=path):
        return api.request(target, body.model_dump(mode="json"), token, expected)

    def part(pid, token=owner, expected=200):
        return api.request(f"/assistant/catalog/parts/{pid}", token=token, expected=expected)

    def revision(pid, rid, suffix="", token=owner, expected=200, binary=False):
        return api.request(f"/assistant/catalog/parts/{pid}/revisions/{rid}"+suffix, token=token, expected=expected, binary=binary)

    # Native operational limits use only this new owner's records. Withdrawal
    # must remain possible with a full daily quota, nearly full storage and a
    # record cap smaller than the actual Unicode withdrawal reason.
    tight = CatalogSettings(record_bytes=8192, user_storage_bytes=8192+WITHDRAWAL_RESERVED_BYTES, project_storage_bytes=8192+WITHDRAWAL_RESERVED_BYTES, user_daily_reviews=1, project_daily_reviews=1)
    tight_intent = request()
    with SessionLocal() as db:
        initial = CatalogStore(db, tight).review(uuid.UUID(board_id), uid, tight_intent)
        duplicate = CatalogStore(db, tight).review(uuid.UUID(board_id), uid, tight_intent)
        assert duplicate["revision"]["revision_id"] == initial["revision"]["revision_id"]
        assert duplicate["part"]["stored_bytes"] == initial["part"]["stored_bytes"]
    pid = initial["part"]["part_id"]
    initial_id = initial["revision"]["revision_id"]
    if content.attributes:
        initial_uuid=uuid.UUID(initial_id)
        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(ComponentSpecClaim).where(ComponentSpecClaim.revision_id==initial_uuid))==len(content.attributes)
        sql_failure(lambda db:db.execute(update(ComponentSpecClaim).where(ComponentSpecClaim.revision_id==initial_uuid).values(field_key="changed")),message="Catalog claim index is derived and immutable")
        sql_failure(lambda db:db.execute(delete(ComponentSpecClaim).where(ComponentSpecClaim.revision_id==initial_uuid)),message="Catalog claim index cannot be detached")
        sql_failure(lambda db:db.execute(text("""INSERT INTO component_spec_claims
          SELECT revision_id,attribute_index,part_id,project_id,owner_user_id,field_key,kind,rating_kind,value_bound,condition_sha256,dimension,
          CASE WHEN kind='quantity' THEN numeric_value+1 ELSE numeric_value END,CASE WHEN kind='text' THEN text_value||' changed' ELSE text_value END,text_sha256
          FROM component_spec_claims WHERE revision_id=CAST(:revision AS uuid) AND attribute_index=0"""),{"revision":initial_id}),message="Catalog claim index does not match its canonical revision")

    stale_check = api.request(check_path, draft, owner)
    assert not stale_check["valid"] and stale_check["issues"][0]["code"] == "catalog_head_changed"
    assert stale_check["current_head"]["revision_id"] == initial_id and stale_check["expected_revision_id"] is None
    with SessionLocal() as db:
        try:
            CatalogStore(db, tight).review(uuid.UUID(second_board), uid, request(values=second_content))
        except HTTPException as error:
            assert error.status_code == 429 and error.detail == {"code": "catalog_capacity_exceeded", "scope": "user"}; db.rollback()
        else:
            raise AssertionError("User storage reservation was ignored across projects")
        assert db.scalar(select(func.count()).select_from(ComponentCatalogPart).where(ComponentCatalogPart.project_id == uuid.UUID(second_project))) == 0
    with SessionLocal() as db:
        try:
            daily = CatalogSettings(user_daily_reviews=1)
            CatalogStore(db, daily).review(uuid.UUID(board_id), uid, request(uuid.UUID(initial_id)))
        except HTTPException as error:
            assert error.status_code == 429 and error.detail["code"] == "catalog_daily_review_limit"; db.rollback()
        else:
            raise AssertionError("Daily accepted-review cap was ignored")
    prefix = "Explicit QA withdrawal "
    with SessionLocal() as db:
        withdrawn = CatalogStore(db, tight).withdraw(uuid.UUID(pid), uid, WithdrawSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=uuid.UUID(initial_id), reason=prefix+"\U0001f9ea"*(4000-len(prefix))))
        assert withdrawn["revision"]["record_bytes"] > tight.record_bytes
        assert withdrawn["part"]["stored_bytes"] < initial["part"]["stored_bytes"]+initial["part"]["withdrawal_reserved_bytes"]
        assert withdrawn["part"]["withdrawal_reserved_bytes"] == 0

    api.request(f"/assistant/boards/{board_id}/catalog", expected=401)
    api.request(f"/assistant/boards/{board_id}/catalog", token=foreign, expected=404)
    submit(request(uuid.UUID(withdrawn["revision"]["revision_id"])), expected=404, token=foreign)
    intent = request(uuid.UUID(withdrawn["revision"]["revision_id"]))
    with ThreadPoolExecutor(max_workers=3) as executor:
        replies = list(executor.map(lambda _: submit(intent), range(3)))
    first = replies[0]
    rid = first["revision"]["revision_id"]
    assert {item["revision"]["revision_id"] for item in replies} == {rid}
    assert first["part"]["version"] == 3 and first["part"]["review_count"] == 2
    changed = intent.model_copy(update={"content": intent.content.model_copy(update={"review_note": "Deliberately changed request-ID input."})})
    submit(changed, 409)
    submit(request(), 409)
    api.request(path, {**request(uuid.UUID(rid)).model_dump(mode="json"), "reviewed_by_user_id": str(uuid.uuid4())}, owner, 422)
    for suffix in ("", "/artifact"):
        revision(pid, rid, suffix, foreign, 404)
    part(pid, foreign, 404)
    api.request(f"/assistant/catalog/parts/{pid}/revisions", token=foreign, expected=404)
    original = revision(pid, rid, "/artifact", binary=True)
    record = SpecRevision.model_validate_json(original)
    assert hashlib.sha256(original).hexdigest() == first["revision"]["record_sha256"] and len(original) == first["revision"]["record_bytes"]
    assert record.review.sources[0].receipt.status == "unparsed" and record.review.content == content

    changed = content.model_copy(deep=True)
    changed.sources[0].pdf_sha256 = "0"*64
    assert submit(request(uuid.UUID(rid), changed), 409)["detail"]["code"] == "spec_source_identity_mismatch"
    changed = content.model_copy(deep=True)
    changed.identity_evidence[0].location.quote = "SOURCE_CITATION_MISMATCH_QA"
    assert submit(request(uuid.UUID(rid), changed), 409)["detail"]["code"] == "spec_citation_text_mismatch"
    amended = submit(request(uuid.UUID(rid), content.model_copy(update={"review_note": "Explicit immutable amended QA review of the same sourced fields."})))
    assert amended["revision"]["previous_revision_id"] == rid and amended["revision"]["previous_sha256"] == first["revision"]["record_sha256"]
    wrong = WithdrawSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=uuid.UUID(rid), reason="Stale withdrawal control.")
    withdraw_path = f"/assistant/catalog/parts/{pid}/withdraw"
    api.request(withdraw_path, wrong.model_dump(mode="json"), owner, 409)
    withdrawal = WithdrawSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=uuid.UUID(amended["revision"]["revision_id"]), reason="Explicit lifecycle QA withdrawal.")
    removed = api.request(withdraw_path, withdrawal.model_dump(mode="json"), owner, 201)
    assert api.request(withdraw_path, withdrawal.model_dump(mode="json"), owner, 201)["revision"]["revision_id"] == removed["revision"]["revision_id"]
    assert SpecRevision.model_validate_json(revision(pid, removed["revision"]["revision_id"], "/artifact", binary=True)).review is None
    replay = submit(intent)
    assert replay["revision"]["revision_id"] == rid and not replay["is_current"] and replay["part"]["state"] == "withdrawn"
    restored = submit(request(uuid.UUID(removed["revision"]["revision_id"])))
    race = [request(uuid.UUID(restored["revision"]["revision_id"])) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        racing = list(executor.map(lambda body: api.request(path, body.model_dump(mode="json"), owner, expected=(201, 409), with_status=True), race))
    assert sorted(status for status, _ in racing) == [201, 409]
    current = next(value for status, value in racing if status == 201)
    assert revision(pid, rid, "/artifact", binary=True) == original
    history, before = [], None
    while True:
        result = api.request(f"/assistant/catalog/parts/{pid}/revisions?limit=2"+("&before="+before if before else ""), token=owner)
        history.extend(result["revisions"])
        if result["next_cursor"] is None:
            break
        before = result["next_cursor"]
    assert [item["version"] for item in history] == list(range(current["part"]["version"], 0, -1))
    assert len({item["revision_id"] for item in history}) == len(history)
    assert api.request(f"/assistant/boards/{board_id}/catalog?state=withdrawn", token=owner)["parts"] == []
    assert api.request(f"/assistant/boards/{board_id}/catalog?state=reviewed&limit=1", token=owner)["parts"][0]["part_id"] == pid

    with SessionLocal() as db:
        alternate_content, _ = compile_identity_variant(db, db.get(DatasheetParseJob, uuid.UUID(parse_id)), case, args.alternate_mpn)
    alternate = submit(request(values=alternate_content))
    first_page = api.request(f"/assistant/boards/{board_id}/catalog?limit=1", token=owner)
    assert first_page["parts"][0]["part_id"] == alternate["part"]["part_id"] and first_page["next_cursor"] == alternate["part"]["part_id"]
    # An amendment must not move an older identity ahead of an already-read
    # cursor and silently omit it from the next creation-order page.
    current = submit(request(uuid.UUID(current["revision"]["revision_id"]), content.model_copy(update={"review_note": "Explicit older-part amendment during creation-order pagination QA."})))
    next_page = api.request(f"/assistant/boards/{board_id}/catalog?limit=1&before={first_page['next_cursor']}", token=owner)
    assert next_page["parts"][0]["part_id"] == pid and next_page["next_cursor"] is None

    # Rejected direct SQL mutations leave every immutable record/source/head
    # untouched; all controls run inside their own rolled-back transaction.
    part_uuid, revision_uuid = uuid.UUID(pid), uuid.UUID(rid)
    for statement in [update(ComponentSpecRevision).where(ComponentSpecRevision.revision_id == revision_uuid).values(record_json="{}"), delete(ComponentSpecRevision).where(ComponentSpecRevision.revision_id == revision_uuid), update(ComponentCatalogPart).where(ComponentCatalogPart.part_id == part_uuid).values(mpn="FORGED_QA"), update(ComponentCatalogPart).where(ComponentCatalogPart.part_id == part_uuid).values(stored_bytes=0), delete(ComponentSpecSource).where(ComponentSpecSource.revision_id == revision_uuid), delete(ComponentCatalogPart).where(ComponentCatalogPart.part_id == part_uuid)]:
        sql_failure(lambda db, statement=statement: db.execute(statement))
    sql_failure(lambda db: db.execute(delete(DatasheetJob).where(DatasheetJob.document_id == uuid.UUID(document_id))), code="23503")
    blank = PartIdentity(manufacturer="Explicit incomplete QA control", mpn=uuid.uuid4().hex, package="CONTROL")
    sql_failure(lambda db: db.add(ComponentCatalogPart(project_id=uuid.UUID(project_id), owner_user_id=uid, identity_sha256=blank.digest(), **blank.model_dump())), message="Catalog part publication is incomplete")

    def inserted_record(db, *, stale=False, corrupt_hash=False, corrupt_size=False):
        catalog = CatalogStore(db)
        saved = catalog.owned(part_uuid, uid)
        moment = db.scalar(select(func.clock_timestamp()))
        new_record = SpecRevision(**{**record.model_dump(by_alias=True), "revision_id": uuid.uuid4(), "version": saved.version+1,
            "previous_revision_id": record.revision_id if stale else saved.head_revision_id, "previous_sha256": first["revision"]["record_sha256"] if stale else saved.head_sha256, "created_at": moment})
        raw = new_record.model_dump_json(by_alias=True).encode()
        db.add(ComponentSpecRevision(revision_id=new_record.revision_id, part_id=part_uuid, project_id=uuid.UUID(project_id), owner_user_id=uid, reviewed_by_user_id=uid, client_request_id=uuid.uuid4(), request_hash="a"*64,
            version=new_record.version, previous_revision_id=new_record.previous_revision_id, previous_sha256=new_record.previous_sha256, state="reviewed", record_json=raw.decode(), record_sha256="0"*64 if corrupt_hash else hashlib.sha256(raw).hexdigest(), record_bytes=len(raw)+int(corrupt_size), created_at=moment))

    sql_failure(lambda db: inserted_record(db, stale=True), message="Specification ownership or revision lineage mismatch")
    sql_failure(lambda db: inserted_record(db, corrupt_hash=True), constraint="ck_component_spec_record_hash")
    sql_failure(lambda db: inserted_record(db, corrupt_size=True), constraint="ck_component_spec_record_size")
    sql_failure(inserted_record, message="Specification source publication is incomplete")
    # Forced commit failure must roll back the derived head, reservations,
    # source publication and daily accepted-review counter together.
    with SessionLocal() as db:
        prior = db.scalar(select(ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope == "user", ComponentCatalogDailyUsage.scope_id == uid))
        db.rollback()
        fault = request(uuid.UUID(current["revision"]["revision_id"]))
        with patch.object(db, "commit", side_effect=RuntimeError("deliberate catalog QA commit fault")):
            try:
                CatalogStore(db).review(uuid.UUID(board_id), uid, fault)
            except RuntimeError:
                db.rollback()
            else:
                raise AssertionError("Commit fault did not roll back")
        assert db.scalar(select(ComponentSpecRevision.revision_id).where(ComponentSpecRevision.client_request_id == fault.client_request_id)) is None
        assert db.get(ComponentCatalogPart, part_uuid).head_revision_id == uuid.UUID(current["revision"]["revision_id"])
        assert db.scalar(select(ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope == "user", ComponentCatalogDailyUsage.scope_id == uid)) == prior

    second = submit(request(values=second_content), target=f"/assistant/boards/{second_board}/catalog/reviews")
    second_pid = second["part"]["part_id"]
    api.request(f"/assistant/boards/{board_id}/catalog?before={second_pid}", token=owner, expected=404)
    api.request(f"/assistant/catalog/parts/{pid}/revisions?before={second['revision']['revision_id']}", token=owner, expected=404)
    revision(second_pid, rid, expected=404)
    api.request(f"/projects/{second_project}", token=owner, expected=204, method="DELETE")
    part(second_pid, expected=404)
    with SessionLocal() as db:
        assert db.get(ComponentCatalogPart, uuid.UUID(second_pid)) is None
        assert db.get(ComponentSpecRevision, uuid.UUID(second["revision"]["revision_id"])) is None
        assert db.get(DatasheetJob, uuid.UUID(second_document)) is None
        assert db.get(DatasheetParseJob, uuid.UUID(second_parse)) is None
        assert db.scalar(select(ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope == "project", ComponentCatalogDailyUsage.scope_id == uuid.UUID(second_project))) == 1
        assert db.get(DatasheetJob, uuid.UUID(document_id)).receipt["status"] == "unparsed"
    if args.browser_library:
        # Build a real multi-page review history through HTTP, respecting the
        # production write limiter and its actual Retry-After response.
        for number in range(max(0, 21-current["part"]["version"])):
            body = request(uuid.UUID(current["revision"]["revision_id"]), content.model_copy(update={"review_note": f"Explicit source-backed UI history QA amendment {number+1}."}))
            deadline = time.monotonic()+130
            while True:
                status, result, headers = api.request(path, body.model_dump(mode="json"), owner, expected=(201, 429), with_headers=True)
                if status == 201:
                    current = result; break
                assert result["detail"] == "Catalog request limit exceeded", result["detail"]
                delay = int(headers["retry-after"])
                assert 0 < delay <= 60 and time.monotonic()+delay <= deadline
                print(json.dumps({"catalog_rate_limit_wait_seconds": delay}), flush=True)
                until = time.monotonic()+delay
                while time.monotonic() < until:
                    time.sleep(min(5, max(0, until-time.monotonic())))
    lookup_proof = None
    if args.browser_lookup:
        quantity = case["lookup_quantity_case"]
        package_label = case["lookup_package_label"]
        assert package_label != content.identity.package and any(package_label in item.location.quote for item in content.identity_evidence if item.location.method == "parsed_text")
        labelled = submit(request(values=package_label_review(content)))
        lookup_path = f"/assistant/boards/{board_id}/catalog/lookup"
        selector = {"kind":"mpn","mpn":content.identity.mpn}
        exact = {**selector,"manufacturer":content.identity.manufacturer,"package":content.identity.package}
        pin = content.attributes[0]
        filters = [{"key":quantity["key"],"target_unit":quantity["target_unit"]},{"key":quantity["key"],"rating_kind":"guaranteed","bound":"maximum"},
            {"key":pin.key,"target_unit":case["lookup_incompatible_target"],"condition_scope":{"status":pin.conditions_status,"conditions":[item.model_dump(mode="json") for item in pin.conditions]}},
            {"key":content.missing[0].key},{"key":"unreviewed_qa_lookup_field"},
            {"key":pin.key,"condition_scope":{"status":"complete","conditions":[{"kind":"text","key":"package","value":package_label}]}}]
        query = {"selector":exact,"field_filter":filters}
        def lookup(body, *, token=owner, expected=200):
            return api.request(lookup_path,body,token,expected)
        def catalog_stats():
            with SessionLocal() as db:
                return (list(db.execute(select(ComponentCatalogPart.part_id,ComponentCatalogPart.version,ComponentCatalogPart.head_revision_id,ComponentCatalogPart.stored_bytes,ComponentCatalogPart.withdrawal_reserved_bytes).where(ComponentCatalogPart.owner_user_id == uid).order_by(ComponentCatalogPart.part_id))),list(db.execute(select(ComponentCatalogDailyUsage.day,ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope == "user",ComponentCatalogDailyUsage.scope_id == uid).order_by(ComponentCatalogDailyUsage.day))))
        before_lookup = catalog_stats()
        lookup(query,token=foreign,expected=404); lookup(query,token=None,expected=401)
        api.request(lookup_path,{"padding":"x"*131072},owner,expected=413)
        lookup({"selector":selector,"field_filter":[{"key":pin.key,"rating_kind":"typical","bound":"maximum"}]},expected=422)
        ambiguous = lookup({"selector":selector,"limit":1})
        assert ambiguous["status"] == "ambiguous" and ambiguous["candidate_count"] == 2 and not ambiguous["attributes"] and ambiguous["record"] is None
        assert len(ambiguous["candidates"]) == 1 and ambiguous["next_cursor"]
        # Amend the older identity between candidate pages without losing it.
        current = submit(request(uuid.UUID(current["revision"]["revision_id"]),content.model_copy(update={"review_note":"Explicit lookup cursor-stability QA amendment; no source claim was changed."})))
        before_lookup = catalog_stats()
        older = lookup({"selector":selector,"limit":1,"before":ambiguous["next_cursor"]})
        assert older["status"] == "ambiguous" and older["candidates"][0]["part_id"] == pid and older["next_cursor"] is None and not older["attributes"]
        lookup({"selector":selector,"before":str(uuid.uuid4())},expected=404)
        result = lookup(query)
        assert result["status"] == "matched" and result["record"]["revision_id"] == current["revision"]["revision_id"]
        assert [item["status"] for item in result["fields"]] == ["matched","scope_not_reviewed","matched","declared_missing","not_reviewed","scope_not_reviewed"]
        assert result["fields"][0]["conversions"][0]["value"] == quantity["expected_value"]
        assert result["fields"][2]["conversions"][0]["reason"] == "incompatible_dimension"
        assert len({item["index"] for item in result["attributes"]}) == len(result["attributes"]) == 2
        assert all(item["receipt"]["status"] == "unparsed" for item in result["provenance"]["sources"])
        assert lookup({"selector":{**selector,"mpn":content.identity.mpn.lower()}})["status"] == "not_found"
        assert lookup({"selector":{"kind":"part","part_id":pid},"expected_head_revision_id":str(uuid.uuid4())})["status"] == "head_changed"
        history = lookup({"selector":{"kind":"part","part_id":pid,"revision_id":rid},"field_filter":filters})
        assert history["selection"] == "pinned_revision" and history["is_current"] is False and history["record"]["sha256"] == first["revision"]["record_sha256"]
        assert catalog_stats() == before_lookup
        with SessionLocal() as db:
            statements = []
            def observe_lookup(_conn,_cursor,statement,_parameters,_context,_many): statements.append(statement)
            connection = db.connection(); event.listen(connection,"before_cursor_execute",observe_lookup)
            try:
                native_lookup = lookup_specs(CatalogStore(db),uuid.UUID(board_id),uid,SpecLookupRequest(**query))
            finally:
                event.remove(connection,"before_cursor_execute",observe_lookup)
            assert native_lookup.record.revision_id == uuid.UUID(current["revision"]["revision_id"])
            assert statements and all(statement.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in statement.upper() for statement in statements)
        search_path = f"/assistant/boards/{board_id}/catalog/search"
        constraint = {"kind":"quantity","key":quantity["key"],"rating_kind":"informational","bound":"exact","condition_scope":{"status":"unspecified","conditions":[]},"relation":"ge","value":quantity["expected_value"],"unit":quantity["target_unit"]}
        search_query = {"manufacturer":content.identity.manufacturer,"mpn_contains":content.identity.mpn,"constraints":[constraint],"limit":1}
        def search(body, *, token=owner, expected=200):
            return api.request(search_path,body,token,expected)
        search(search_query,token=foreign,expected=404);search(search_query,token=None,expected=401)
        search({**search_query,"constraints":[{key:value for key,value in constraint.items() if key != "condition_scope"}]},expected=422)
        scan = search(search_query)
        assert scan["scanned"] == 1 and not scan["complete"] and scan["next_cursor"]
        assert scan["candidates"][0]["head"]["part_id"] == labelled["part"]["part_id"] and scan["candidates"][0]["status"] == "unknown"
        search({**search_query,"cursor":scan["next_cursor"],"limit":2},expected=400)
        search({**search_query,"cursor":scan["next_cursor"],"outcome":"met"},expected=400)
        search({**search_query,"cursor":scan["next_cursor"]+"tampered"},expected=400)
        ids, pages = [], 0
        while True:
            ids.extend(item["head"]["part_id"] for item in scan["candidates"]);pages += 1
            if scan["complete"]: break
            scan = search({**search_query,"cursor":scan["next_cursor"]})
            assert pages < 10
        assert len(ids) == len(set(ids)) == 3 and set(ids) == {pid,labelled["part"]["part_id"],alternate["part"]["part_id"]}
        selected=search({**search_query,"outcome":"met","limit":5})
        assert selected["selection_index"] == "catalog_claims/1" and selected["classification_counts"] == {"total":3,"met":1,"not_met":0,"unknown":2}
        assert selected["scanned"] == 1 and selected["candidates"][0]["head"]["part_id"] == pid and selected["complete"]
        unknown=search({**search_query,"outcome":"unknown","limit":5})
        assert unknown["scanned"] == 2 and all(item["status"] == "unknown" for item in unknown["candidates"])
        none=search({**search_query,"outcome":"met","constraints":[{**constraint,"unit":"A"}],"limit":5})
        assert none["scanned"] == 0 and none["classification_counts"]["unknown"] == 3 and none["complete"]

        qualified_search = {**search_query,"package":content.identity.package,"mpn_contains":None,"limit":5}
        scan = search(qualified_search)
        own = next(item for item in scan["candidates"] if item["head"]["part_id"] == pid)
        assert own["status"] == "met" and own["checks"][0]["observation"]["value"] == next(item.value for item in content.attributes if item.key == quantity["key"])
        strict = {**constraint,"relation":"gt"}
        scan = search({**qualified_search,"constraints":[strict,{**constraint,"rating_kind":"guaranteed","bound":"maximum"}]})
        own = next(item for item in scan["candidates"] if item["head"]["part_id"] == pid)
        assert own["status"] == "not_met" and [item["status"] for item in own["checks"]] == ["not_met","unknown"]
        assert search({**search_query,"mpn_contains":"%"})["candidates"] == []
        assert search({**search_query,"mpn_contains":content.identity.mpn.lower()})["candidates"] == []
        if text_case := case.get("lookup_text_case"):
            text_predicate = {"kind":"text","key":text_case["key"],"rating_kind":"informational","condition_scope":{"status":"complete","conditions":[{"kind":"text","key":text_case["condition_key"],"value":text_case["condition_value"]}]},"relation":"eq","value":text_case["value"]}
            text_scan = search({**qualified_search,"constraints":[text_predicate]})
            own = next(item for item in text_scan["candidates"] if item["head"]["part_id"] == pid)
            assert own["status"] == "met" and own["checks"][0]["observation"]["kind"] == "text" and own["checks"][0]["observation"]["canonical"] is None
            text_scan = search({**qualified_search,"constraints":[{**text_predicate,"relation":"ne"}]})
            assert next(item for item in text_scan["candidates"] if item["head"]["part_id"] == pid)["status"] == "not_met"
        assert catalog_stats() == before_lookup
        from server.assistant.catalog_search import CatalogSearchRequest, search_catalog
        from server.core.config import settings as qa_settings
        with SessionLocal() as db:
            statements = []
            connection = db.connection();event.listen(connection,"before_cursor_execute",observe_lookup)
            try:
                native_search = search_catalog(CatalogStore(db),uuid.UUID(board_id),uid,CatalogSearchRequest(**qualified_search),qa_settings.jwt_secret_key)
            finally:
                event.remove(connection,"before_cursor_execute",observe_lookup)
            assert native_search.scanned and statements and all(statement.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in statement.upper() for statement in statements)
        with SessionLocal() as db:
            indexed_store=CatalogStore(db)
            with patch.object(indexed_store,"record",wraps=indexed_store.record) as load_record:
                selected=search_catalog(indexed_store,uuid.UUID(board_id),uid,CatalogSearchRequest(**{**search_query,"outcome":"met","limit":5}),qa_settings.jwt_secret_key)
            assert selected.scanned == 1 and load_record.call_count == 1 and load_record.call_args.args[0] == uuid.UUID(pid)
        with SessionLocal() as db:
            count=db.scalar(select(func.count()).select_from(ComponentSpecClaim).where(ComponentSpecClaim.project_id==uuid.UUID(project_id)))
            assert count>0
            db.execute(delete(Project).where(Project.project_id==uuid.UUID(project_id),Project.owner_user_id==uid));db.flush()
            assert db.scalar(select(func.count()).select_from(ComponentSpecClaim).where(ComponentSpecClaim.project_id==uuid.UUID(project_id))) == 0
            db.rollback()
            assert db.scalar(select(func.count()).select_from(ComponentSpecClaim).where(ComponentSpecClaim.project_id==uuid.UUID(project_id))) == count

        lookup_proof = {"record_sha256":result["record"]["sha256"],"selection_read_only":True,"ambiguity_did_not_select":True,"candidate_pagination_across_amendment":True,"search_source_predicates":True,"search_signed_pagination":True,"indexed_selection_only_loaded_match":True,"index_cascade_rollback":True,"variant_part_id":labelled["part"]["part_id"]}
    fixture = {"board_id": board_id, "project_id": project_id, "document_id": document_id, "part_id": pid, "content": content.model_dump(mode="json"), "email": email, "password": password,
        "oldest_revision_id": initial_id, "oldest_sha256": initial["revision"]["record_sha256"], "citation": content.attributes[0].citations[0].model_dump(mode="json") if content.attributes else content.identity_evidence[0].model_dump(mode="json")}
    if args.browser_lookup:
        fixture.update(variant_part_id=labelled["part"]["part_id"],quantity=case["lookup_quantity_case"],text_case=case.get("lookup_text_case"))
    if args.browser_authoring:
        fixture.update(authoring_fixture())
    browser = browser_check(Path(__file__).resolve().parents[2], fixture, library=args.browser_library, authoring=args.browser_authoring, lookup=args.browser_lookup) if args.browser or args.browser_library or args.browser_authoring or args.browser_lookup else None
    if args.browser_lookup:
        withdrawn_lookup = lookup(query)
        scan = search(qualified_search)
        own = next(item for item in scan["candidates"] if item["head"]["part_id"] == pid)
        assert own["status"] == "unknown" and own["checks"][0]["reason"] == "withdrawn" and own["checks"][0]["observation"] is None
        assert withdrawn_lookup["status"] == "withdrawn" and not withdrawn_lookup["attributes"] and withdrawn_lookup["provenance"] is None
        pinned = lookup({"selector":{"kind":"part","part_id":pid,"revision_id":rid},"field_filter":filters})
        assert pinned["status"] == "matched" and not pinned["is_current"] and pinned["current_head"]["state"] == "withdrawn"
    print(json.dumps({"verification": "passed", "board_id": board_id, "project_id": project_id, "document_id": document_id, "parse_id": parse_id, "part_id": pid,
        "pinned_revision_id": rid, "pinned_record_sha256": first["revision"]["record_sha256"], "pinned_record_bytes": len(original), "final_version": part(pid)["version"], "browser": browser,
        "alternate_part_id": alternate["part"]["part_id"], "part_pagination_across_amendment": True, "preflight": {"content_sha256": checked["content_sha256"], "select_only": True, "publication": "not_created", "admission_checked": False}, "lookup":lookup_proof,"source_claim_scope": "explicit opt-in identity and supplied-field QA only", "inference_used": False}, indent=2))


if __name__ == "__main__":
    main()
