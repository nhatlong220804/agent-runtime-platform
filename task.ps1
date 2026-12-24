<#
.SYNOPSIS
  Local task runner for the agent runtime platform (Windows). Mirrors the plan commands without needing make.
.EXAMPLE
  .\task.ps1 setup
  .\task.ps1 lint
  .\task.ps1 test
  .\task.ps1 test-integration
  .\task.ps1 smoke
  .\task.ps1 rollback -Tag v0.1.0-rc.1
#>
param(
  [Parameter(Position = 0)]
  [ValidateSet("setup", "lint", "test", "test-integration", "migrate", "run-api", "run-worker", "smoke", "k8s-apply", "k8s-status", "k8s-delete", "rollback", "clean")]
  [string]$Task = "test",
  [string]$Tag = ""
)

$ErrorActionPreference = "Stop"
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

function Invoke-Task {
  param([string]$Name)
  switch ($Name) {
    "setup" {
      if (-not (Test-Path ".\.venv\Scripts\python.exe")) { python -m venv .venv }
      & .\.venv\Scripts\python.exe -m pip install -U pip
      & .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
    }
    "lint" {
      & $py -m ruff check src tests scripts
    }
    "test" {
      & $py -m pytest -m "not integration"
    }
    "test-integration" {
      & $py -m pytest -m integration
    }
    "migrate" {
      & $py -m alembic upgrade head
    }
    "run-api" {
      & $py -m uvicorn agent_platform.api.app:create_app --factory --host 0.0.0.0 --port 8000
    }
    "run-worker" {
      & $py -m agent_platform.worker
    }
    "smoke" {
      & $py scripts\smoke.py
    }
    "k8s-apply" {
      kubectl apply -k deploy\k8s
    }
    "k8s-status" {
      kubectl -n agent-platform get pods,jobs,svc,pvc
    }
    "k8s-delete" {
      kubectl delete -k deploy\k8s
    }
    "rollback" {
      if (-not $Tag) { throw "usage: .\task.ps1 rollback -Tag <image-tag>" }
      $env:APP_TAG = $Tag
      docker compose up -d --no-build
    }
    "clean" {
      Get-ChildItem -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
      Get-ChildItem -Recurse -Directory -Filter ".pytest_cache" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
      Get-ChildItem -Recurse -Directory -Filter ".ruff_cache" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    }
  }
}

Invoke-Task $Task
