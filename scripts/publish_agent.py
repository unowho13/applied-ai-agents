"""Publish an agent's built instructions as a new (immutable) version of its Foundry prompt agent.

  python3 scripts/publish_agent.py site-assistant --env dev

Uses the model set for that environment in agent.json (model.dev / model.prod), the strict JSON output
schema and no tools (input/output boundaries). Prints the new version. Signs in with the active Azure
identity (GitHub OIDC in CI). Rollback = publish again from an earlier commit.
"""
import argparse, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_knowledge  # noqa: E402
from scorecard import agent_definition  # noqa: E402

ROOT = build_knowledge.ROOT

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("agent")
    ap.add_argument("--env", default="dev")
    a = ap.parse_args()
    cfg = json.load(open(os.path.join(ROOT, "agents", a.agent, "agent.json"), encoding="utf-8"))
    endpoint = cfg["environments"][a.env]["projectEndpoint"]
    deployment = cfg["model"][a.env]
    if not endpoint or not deployment:
        raise SystemExit(f"agent.json has no projectEndpoint or model for '{a.env}'")
    name = cfg["name"]
    report = build_knowledge.build(a.agent)  # in search mode the pack is still built: it lists the prices answers may quote
    if cfg.get("search", {}).get("mode", {}).get(a.env) == "search":
        name = cfg["search"]["agentName"]
        file, what = "search-instructions.md", "search"
        if not os.path.exists(os.path.join(ROOT, "agents", a.agent, "build", "index.json")):
            raise SystemExit("no search index: run scripts/build_index.py first")
    else:
        file, what = "instructions.md", f"pack {report['sha256']}"
        if report.get("overBudget"):
            raise SystemExit("knowledge pack is over budget")
    instructions = open(os.path.join(ROOT, "agents", a.agent, "build", file), encoding="utf-8").read()
    from azure.ai.projects import AIProjectClient
    from azure.ai.projects.models import PromptAgentDefinition
    from azure.identity import DefaultAzureCredential
    project = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
    v = project.agents.create_version(agent_name=name,
                                      definition=PromptAgentDefinition(agent_definition(deployment, instructions, cfg.get("output"))))
    print(f"Published {name} version {getattr(v, 'version', '?')} on {deployment} ({what})")
