---
name: ansa-biw-preprocess
description: Assemble and audit a body-in-white FE pre-processing model from mixed CATIA or STEP parts and connection-reference geometry. Use for whole-BIW scope classification, instance placement, midsurface mesh batches, manual/solid recovery, spot and seam welds, adhesive, hardware interfaces, assembly checkpointing and model delivery. Routes to the existing ANSA part and joint skills and requires engineering evidence for exclusions, mesh and connection coverage.
metadata:
  agent_created: true
---

# BIW assembly pre-processing in ANSA

Use this skill when independently processed parts must become one connected structural model. Keep the CAD instance, connection-reference body, physical joint and solver element identities distinct. Read the relevant existing skills at each stage.

## Scope and source inventory

1. Choose the model scope and solver deck with the user. For a stiffness-oriented BIW, a structural bare-body shell/solid model is a reasonable starting scope. Fixed glass with adhesive, closures, NVH parts, fasteners and compliance require explicit modelling decisions. Record the material source, unit system, target size/quality criteria and any provisional material properties.
2. Inventory every source instance once. For the CATIA delivery format with the Chinese index and QA JSON, run `scripts/inventory.py --source <CAD> --index <index.csv> --qa <qa.json> --out <stage>` (optional `--verify-sha`). This is a read-only metadata audit and a routing proposal; all dispositions are initially `pending_review`. It does not inspect geometry, verify position or infer physical joint count.
3. Establish a canonical instance ID, source relative filename, source body identifier and assembly transform. Repeated leaf codes can identify different installed pieces. For non-identity instances, obtain the full source assembly transform, verify using the assembly or independent positional landmarks, and bake it into derived single-instance geometry or apply it exactly once to the derived FE/axis data. Never infer the transform from a part number or an old deck's apparent offset. Treat an unverified transform as a hold on that instance and its dependent joints.
4. Classify by authoritative BOM/metadata, assembly function, geometry and interface evidence in that order. Names and bounding boxes propose queues. A generic bracket, panel or unknown name needs geometry evidence. A glass pillar can be structural metal; a welded nut or stud is hardware; a welded plate is a structural candidate. Distinguish rigid metal inserts from rubber bushings. A small-area part may be an important reinforcement.

Use separate reviewed input lists for shell candidates, structural solid or variable-thickness candidates, hardware, glass/nonstructural candidates, connection references and unknowns. Never run a mixed target/reference directory through the mesh or weld builders. A part proposed for exclusion still needs a reason, interface impact, and review disposition.

## Part meshing and exception recovery

- `../ansa-midsurface-mesh/SKILL.md` is the single-part and batch workflow. Pilot the mesh presets and geometry recovery on representative sheet, deep draw, small reinforcement, perforated interface and suspected non-sheet parts. Retain input hashes and exact settings. Use unique output names and an instance-to-FE part/PID map; preserve separate mesh nodes at joint interfaces.
- Run standard Skin and one documented repair retry. Review the actual class, geometry, thickness, normal, free edges, quality histogram, disconnected components, volume/mass error and material read-back for each output. A solver deck needs bound material, and any provisional values must be declared.
- A failed Skin does not decide the part's role. Diagnose geometry gaps/overlaps, thickness distribution and intended load path. Try Casting `middle` or `autosurf` as appropriate in separate timed runs. `autosurf` does not honor project mpar/qual; recheck quality and justify use. Recover per region by manual mid-surfacing, topology repair, local remesh or variable-gauge PSHELLs. Non-shell structural parts require a verified volume mesh or a justified equivalent with interface mapping. A geometry-only or timed-out item is unresolved until its FE and interfaces pass.
- Do not turn failed parts into omitted parts by changing the success denominator. Keep a reviewed part ledger with one row per source instance and mutually exclusive final state (`shell_accepted`, `solid_accepted`, `equivalent_accepted`, `interface_only`, `excluded_reviewed`, or `unresolved`). Record failure reason, attempts, next action, region/criticality and artifact paths. For equivalent or excluded rows document the idealisation or exclusion and its dependencies. Only accepted FE enter the structural assembly.

## Connection extraction and realization

1. First save the shell/solid assembly and create an independent extraction workspace. `base.Open` can replace the active database; use explicit checkpoint/reload between stages. Map CAD body signatures (source file, body name, center/bbox, geometry evidence) to stable reference IDs. Compare imported groups and filtered/unmeasured records with source metadata; escalate differences instead of treating imported properties as the source body count.
2. Route weld references into spot, seam or uncertain geometry; use geometric proportions, cylinders/axis, continuity and local panel intersections. Route adhesive libraries separately by reference family. A small adhesive body must not enter a weld audit. In a combined extraction JSON use `spot_audit.py --tag WELD`; add only reviewed bodies to the build input. Keep raw to candidate to accepted joint mappings many-to-many, and explicitly track duplicates, seams split into segments and multiple CAD bodies belonging to the same physical joint.
3. Use the appropriate skill and run its local verification after each stage:

| Family | Skill and representation | Evidence |
| --- | --- | --- |
| Spot weld | `../ansa-spot-weld/SKILL.md` — ACM solid + RBE3 | known intersected layers, correct PIDs, FE read-back, fallback separately justified |
| Seam weld | `../ansa-seam-weld/SKILL.md` — centerline and selected FE representation | matched plate pair, original length vs realized segment length, partial segments |
| Structural/patch adhesive | `../ansa-adhesive-connection/SKILL.md` — RBE3-HEXA-RBE3 or verified equivalent | two intended plates, gap, class/material, no collapsed bricks, forced gap record |
| Bolts/studs | `../ansa-bolt-connection/SKILL.md` — RBE2 ring and CBAR or single-side interface | coaxial holes, actual ring coverage, orientation/diameter and intended pair |
| Rubber bushings | `../ansa-bushing-connection/SKILL.md` — RBE2/CBUSH/PBUSH | rubber and bore confirmed, local axes and six stiffness values, source/placeholder |

4. Candidate support from distance searches is a prefilter. Confirm true mating surfaces, normals/stack order, local mesh and designed interface. Never globally expand a radius just to increase realization coverage. For one-side/floating references, first check position, missing structural parts, repeated geometry, excluded partners and local mesh. Retry only after diagnosing a specific cause. Keep excluded-part connections and unresolved connections visible with a reason, and distinguish from confirmed valid joints. A missing part on a major load path blocks final model acceptance.
5. Use one consistent ID namespace and retain a local-to-global mapping for GRID/EID/PID/MID and actual created FE IDs. Builders that assemble `nas_dir` from scratch can discard earlier connections; inspect their entry point and integrate through a verified cumulative checkpoint or explicit delta with ID collision checks. Preserve connection definitions and representations in the ANSA database. Verify earlier stage counts/identity after every later stage. Never globally equivalence nodes across separate shell parts or alter existing joint representations to clear a check without engineering evidence.

## Final engineering gates and deliverables

- Reconcile every source instance and every connection reference. Report structural coverage using required structural instances as the denominator, and joint coverage using validated in-scope physical joint candidates. Publish both the numerator and denominator. For seams also report covered length; keep CAD body/group counts separate.
- Audit full assembled FE and the exported Nastran deck: unique IDs and valid references; property and material closure; grid dependency conflicts by DOF; orphan/disconnected structural components; degenerate elements; local shell/solid quality, thickness/gap; connection representation and intended endpoint read-back. Compare entire deck before/after each connection stage and audit cross-family RBE/MPC conflicts. Use `seam_solver_prep.py` for read-only rigid dependency diagnostics where applicable; its rigid conversion is a separate modelling choice, not a general repair.
- Reopen final `.ansa` in an independent session and read the exported `.nas` back. If solver and materials are available, run a data check plus a small, justified stiffness/connectivity smoke load with explicit constraints (or free-free modal diagnostic). Record solver errors/warnings, load/reaction balance, rigid modes or displacement and load-path anomalies. This validates model behaviour under the stated assumptions; design-level results require authoritative materials, geometry and connection specifications.
- Save source ledger, part and connection exception ledgers, raw/processed QA, settings and provenance; intermediate checkpoints, final ANSA/NAS and screenshots showing structure, mesh details and each connection family. Provide a sanitized case page with measured counts, verified recovery examples, engineering tradeoffs, before/after visuals and honest limitations. Raw geometry, full solver decks, identifiers and sensitive vehicle images remain local unless the user confirms disclosure rights.

For a project with a local case plan, use its reviewed acceptance schedule and data-specific execution prompts. Keep project-specific targets tied to that project's scope and evidence.
