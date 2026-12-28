## MODIFIED Requirements

### Requirement: Gate Execution and Report
`gates.run` SHALL execute enabled gates in dependency order by stage and tier, produce a `gate-report v1`, and exit with code 2 when any enabled hard gate fails, times out, or errors. When a change carries a pinned workflow profile, phase gate-evidence validation MUST enforce the profile's minimum tier and required stages: `standard` and `strict` changes require `review` and `sync` reports whose tier rank is at least `normal`, and a report below the profile minimum MUST NOT satisfy the phase check even if the caller passed a lower expected tier. `simple` and legacy changes retain the pre-existing gate evidence behavior (legacy requires the existing stage evidence; `simple` does not require gate evidence).

#### Scenario: Hard gate failure blocks
- **WHEN** an enabled hard gate exits non-zero during the review stage
- **THEN** the report summary status is `blocked` and the command exits with code 2

#### Scenario: Soft gate failure warns only
- **WHEN** only enabled soft gates fail
- **THEN** the report summary status is `passed_with_warnings` and the command exits with code 0

#### Scenario: Report below profile minimum tier is rejected
- **WHEN** a `standard` or `strict` change has only a `fast` tier `evidence/gates-review.json` or `evidence/gates-sync.json`
- **THEN** `check_phase` blocks with diagnostic `gates.tier-below-profile` and remedy to rerun gates at tier `normal` or higher, regardless of the `tier` argument passed to `check_phase`

#### Scenario: Default requirement gate run uses profile minimum tier
- **WHEN** a caller invokes `run_requirement_gates` for a `standard` or `strict` change without specifying a tier
- **THEN** Core runs gates at the profile minimum tier (`normal`), and with a higher explicit tier the report satisfies the profile minimum requirement

#### Scenario: Simple change does not require gate evidence
- **WHEN** a `simple` change reaches its active phases without any `gates-*.json` evidence file
- **THEN** phase checks do not require gate evidence and do not emit gate-missing diagnostics
