# Domain-Driven Design Modeling

Use DDD during DESIGN when the change touches complex business rules or crosses domain boundaries. It guides RAMER MODEL (backend) and RADIR DECOMPOSE (frontend-facing contracts); it never creates a second lifecycle or task list. Projects may already have their own DDD mapping in `CLAUDE.md`/path context — follow that first.

## Strategic design

- **Ubiquitous language**: use the domain vocabulary directly in code identifiers, fields, APIs and specs; reject technical synonyms for business concepts.
- **Subdomains**: distinguish core, supporting and generic subdomains; invest modeling depth where the business risk is.
- **Bounded contexts**: name each boundary; the same word may mean different things in different contexts — that is a boundary, not a conflict. Avoid a single shared model across contexts.
- **Context mapping**: make relationships explicit (shared kernel, customer/supplier, conformist, ACL translation); translate foreign models at the boundary instead of leaking them inward.

## Tactical design

- **Entities / value objects**: identity where lifecycle matters; immutable value objects for validated measures, money, ranges, coordinates.
- **Aggregates**: one aggregate root owns invariants and consistency boundaries; external references use identifiers, not object graphs.
- **Domain services**: stateless operations that do not belong to one entity; keep repositories/ports at domain boundaries.
- **Domain events / ports**: express meaningful state transitions; define ports for persistence/external systems and implement adapters in outer layers.
- **Invariants and errors**: encode validation and domain errors explicitly; map errors to the project's error contract in adapters/interfaces.

## Practical checklist

- Which bounded context owns each new concept? Does the dependency direction point inward?
- Are aggregate invariants enforced inside the root? Are cross-aggregate operations eventually consistent or transactional?
- Are persistence, transport and third-party shapes kept outside the domain (ACL)?
- Are names aligned with ubiquitous language across specs, code and migrations?
- Record material modeling decisions as `D<n>` in `design.md` and map risks to verification.

HEK gates such as `backend.java.ddd-compliance` and `backend.python.architecture-boundary` verify structural conventions; they complement, not replace, modeling. Related: `references/abstraction-first.md`, `references/backend.md`.
