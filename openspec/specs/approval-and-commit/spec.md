# approval-and-commit Specification

## Purpose
定义 hek_core 的多仓提交能力：各仓保持独立且允许在 GUI 内执行提交。

## Requirements

### Requirement: Independent Per-Repository GUI Commit
The GUI SHALL allow committing changed files in each repository independently while respecting repository hooks, never auto-committing, force-pushing, or bypassing `--no-verify` by default.

#### Scenario: Commit one repository
- **WHEN** the user confirms a commit for `backend-api`
- **THEN** only that repository creates a commit with the selected files and message, hooks run, and other repositories remain unchanged

#### Scenario: Commit failure
- **WHEN** a repository commit fails
- **THEN** the failure is reported for that repository while already committed repositories and other repositories remain unaffected
