# Abstraction-First Modeling

Contract-first modeling is part of the SDD DESIGN phase (RAMER MODEL / RADIR DECOMPOSE): define stable abstractions and contracts before concrete implementation. It is a design checklist, not a separate lifecycle or approval step.

## ACL translation

Every requirement passes through three layers before implementation:

```text
Verbal requirement → [ACL translation] → Domain contract → Concrete implementation
```

- **A — Abstraction**: distill the requirement into stable concepts and boundaries.
- **C — Contract**: define interfaces, DTOs/contracts, errors and ownership between components.
- **L — Logic**: implement concrete behavior inside the contract's constraints.

An anti-corruption layer (ACL) translates external models/configurations into domain terms; domain code must not depend on transport, persistence or third-party shapes directly.

## Contract-first coding order

1. Write or update the contract first (versioned schema, interface, diagnostic codes, request/response shapes, ports) in the owning module.
2. Add types, invariants and failure semantics visible to callers.
3. Implement concrete adapters/use cases behind the contract.
4. Add focused verification for positive, negative and boundary behavior.

## Design rules

- Prefer composition and polymorphism over conditional sprawl and copy-paste variants.
- Keep domain logic independent of outer layers; dependencies point inward.
- Make compatibility explicit (nullability, defaults, versioning, error mapping) before code.
- If implementation reveals a contract mismatch, stop, update the OpenSpec artifacts and request renewed design confirmation instead of silently changing the contract.
- Record the chosen boundary and rejected alternatives as `D<n>` decisions in `design.md`.

Related: `references/backend.md`, `references/ddd-modeling.md`, `references/design-review.md`.
