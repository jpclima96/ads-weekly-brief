"""Guards on the GitHub workflows: only a manual workflow may see the API key."""

from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _on_block(text: str) -> str:
    """The trigger block: from the top-level `on:` key to the next top-level key."""
    lines = text.splitlines()
    i = lines.index("on:")
    block = []
    for line in lines[i + 1 :]:
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        block.append(line)
    return "\n".join(line.split("#", 1)[0] for line in block if "description:" not in line)


def test_automatic_workflows_never_see_the_api_key():
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text()
        triggers = _on_block(text)
        automatic = any(t in triggers for t in ("push", "pull_request", "schedule"))
        if automatic:
            assert "secrets.ANTHROPIC_API_KEY" not in text, path.name
            assert "ANTHROPIC_API_KEY:" not in text, path.name
            assert "--writer agent" not in text, path.name
            assert "id-token: write" not in text, path.name


def test_agent_eval_is_manual_only():
    text = (WORKFLOWS / "agent-eval.yml").read_text()
    triggers = _on_block(text)
    assert "workflow_dispatch" in triggers
    assert "push" not in triggers and "pull_request" not in triggers and "schedule" not in triggers
    # Keyless: workload identity federation, never a stored API key.
    assert "id-token: write" in text
    assert "vars.ANTHROPIC_FEDERATION_RULE_ID" in text
    assert "audience=https://api.anthropic.com" in text
    assert "ANTHROPIC_API_KEY" not in text
    assert "${{ inputs." not in text.split("steps:", 1)[1]  # inputs only through env vars
