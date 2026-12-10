from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load_ci_workflow() -> dict:
    assert CI_WORKFLOW_PATH.is_file(), f"Missing CI workflow at {CI_WORKFLOW_PATH}"
    parsed = yaml.safe_load(CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return parsed


def test_ci_workflow_triggers_and_jobs_present() -> None:
    if not (REPO_ROOT / "docker-compose.yml").is_file():
        return

    workflow = _load_ci_workflow()
    # PyYAML parses unquoted `on:` as boolean True
    triggers = workflow.get("on") or workflow.get(True)
    assert isinstance(triggers, dict)
    assert "push" in triggers
    assert "pull_request" in triggers

    jobs = workflow.get("jobs", {})
    assert "backend-test" in jobs
    assert "frontend-checks" in jobs
    assert "e2e-playwright" in jobs


def test_ci_backend_job_runs_ruff_and_pytest_with_services() -> None:
    if not (REPO_ROOT / "docker-compose.yml").is_file():
        return

    workflow = _load_ci_workflow()
    backend_job = workflow["jobs"]["backend-test"]
    services = backend_job.get("services", {})
    assert "postgres" in services
    assert "redis" in services

    commands = "\n".join(
        step.get("run", "") for step in backend_job.get("steps", []) if isinstance(step, dict)
    )
    assert "ruff check" in commands
    assert "pytest" in commands


def test_ci_e2e_job_depends_on_checks_and_runs_playwright() -> None:
    if not (REPO_ROOT / "docker-compose.yml").is_file():
        return

    workflow = _load_ci_workflow()
    e2e_job = workflow["jobs"]["e2e-playwright"]
    needs = set(e2e_job.get("needs", []))
    assert {"backend-test", "frontend-checks"}.issubset(needs)

    commands = "\n".join(
        step.get("run", "") for step in e2e_job.get("steps", []) if isinstance(step, dict)
    )
    assert "docker compose up" in commands
    assert "scripts/smoke.sh" in commands
    assert "PLAYWRIGHT_BASE_URL" in commands
    assert "test:e2e" in commands
    assert "docker compose down" in commands
