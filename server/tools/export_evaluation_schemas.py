"""Export closed evaluation manifests; semantic partition checks also apply."""
import json
from pathlib import Path

from server.assistant.evaluation_scope import ScopeStudy


if __name__=="__main__":
    schema={"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/assistant_scope_study/1",**ScopeStudy.model_json_schema()}
    target=Path(__file__).resolve().parents[2]/"docs/assistant/scope_benchmark_manifest.schema.json"
    target.write_text(json.dumps(schema,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
