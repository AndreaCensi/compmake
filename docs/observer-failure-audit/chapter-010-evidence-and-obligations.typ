== Scope and obligation <audit:compmake-pyreadline>

#text("Established source and published-release packaging defect; Operations fallback, with console platform and optional-dependency contract to be settled before implementation.")

#text("Repair Compmake source/release dependency packaging so optional readline fallback does not make ordinary wheel-only tool preparation unsatisfiable.")

#text("Evidence was read on 2026-10-10 against exact source 0852a1888ac7a9fcee72b4db733349bbdd955f08. This binder retains a supplemental current observation; no source fix or release publication is represented as complete.")

=== Paired source and release evidence <audit:compmake-pyreadline-evidence>

#text("Current observer source-CI preparation cannot resolve its normal Python tool wheel closure: pip download --only-binary=:all: reports no matching distribution for pyreadline (from compmake-z7). The preceding ignored incompatible release warning changes diagnostic text, but does not create the missing wheel.")

#text("Ordinary published compmake-z7 7.3.2609221657 wheel METADATA unconditionally contains Requires-Dist: pyreadline. Pinned and unconstrained latest lookups returned the same version and identical wheel bytes. Archive SHA256 20d27a2022c6be7d05404ecc833b7413eee2ec099265eb64a3a755ff602d5e69; METADATA SHA256 998d31746a5a0a4bb84584e470b95603df26f40eb054256c9b7648fe2b5e0dd1.")

#text("Authenticated source ref observations place z7-stage-lupa and the peeled v7.3.2609221657/z7-stage release tag at 0852a1888ac7a9fcee72b4db733349bbdd955f08. All manifests were read by this exact commit from the bare repository, not local HEAD.")

#text("project.pp1.yaml:20 and pyproject.toml:18 declare pyreadline without an environment marker or extra. setup.py:16 uses the descriptor install_requires directly. The source manifest and published wheel agree: this unconditional dependency is a producer packaging contract problem, not evidence that the publisher or installed resolver removed an existing marker.")

#text("src/compmake/console.py:35-59 first imports standard readline, falls back to pyreadline only when that import fails, and logs a warning then returns None when neither module is available. config_list.py:99 enables attempted readline by default. Preserve this console behavior and qualify supported platforms instead of silently deleting the fallback.")

#text("Complete binary-only discovery read all 49 configured boards; no dedicated compmake board or repository component was exposed. ZR138 already tracks supervised Python CI templating for the same repository and is preserved unchanged because it is a different obligation. Operations is the explicit fallback for this packaging defect.")

#text("Native pip and published wheel receipts: /Volumes/work3/zupermind/z7-stage-lupa/zuper-utils-build-v7.worktree.OPS-144.z7-stage-v7-2610-OPS-144-source-ci-correction/tmp/source-ci-correction/pinned-wheel-replay-20261010-131218/error-projection.safe.txt; /Volumes/work3/zupermind/z7-stage-lupa/zuper-utils-build-v7.worktree.OPS-144.z7-stage-v7-2610-OPS-144-source-ci-correction/tmp/source-ci-correction/compmake-metadata-20261010-131445/receipt.safe.json. Exact source hashes and refs: /Volumes/work3/zupermind/z7-stage-lupa/zuper-utils-build-v7.worktree.OPS-144.z7-stage-v7-2610-OPS-144-observer-reconciliation/tmp/OPS-144-failure-audit-20261010/kanban/compmake-source-projection.safe.json and /Volumes/work3/zupermind/z7-stage-lupa/zuper-utils-build-v7.worktree.OPS-144.z7-stage-v7-2610-OPS-144-observer-reconciliation/tmp/OPS-144-failure-audit-20261010/kanban/compmake-authoritative-refs.safe.txt.")

#text("This is a supplemental current source-CI limitation outside the 397 frozen root inventory. It is separate from the observer diagnostic classifier correction and the native conditional-marker defect OPS-166. No custom patched wheel, installation, source repair or publication is claimed by this tracking pass.")

#link("https://github.com/AndreaCensi/compmake/tree/z7-stage-lupa")[#text("Compmake source branch")]

#link("https://github.com/AndreaCensi/compmake/commit/0852a1888ac7a9fcee72b4db733349bbdd955f08")[#text("Immutable current source")]

#link("https://github.com/AndreaCensi/compmake/tree/v7.3.2609221657/z7-stage")[#text("Published release tag")]

#text("Authoritative PR246 head 44f53eae3a856e0123b7db6fea1b9a451c686f92, pipeline 4788, test-313-src job 9196: pre-circle-tests exited 2; native wheel_resolve child exited 1 before generator/canonical execution. All five native preparation artifacts were captured with no gaps. Local read-only replay reproduced the actual 287-byte pip stderr; a narrow observer classifier correction now identifies no_matching_distribution but still refuses preparation.")

#link("https://app.circleci.com/pipelines/github/zupermind/zuper-utils-build/4788/workflows/4e306453-e639-4b5f-a7b2-4cd8284f6291/jobs/9196")[Current preparation failure]

#link("https://github.com/zupermind/zuper-utils-build/commit/44f53eae3a856e0123b7db6fea1b9a451c686f92")[Immutable affected observer source]

=== Acceptance and boundaries <audit:compmake-pyreadline-acceptance>

+ #text("Determine and document the supported platform and optional console dependency contract for standard readline and the pyreadline fallback; preserve existing interactive console behavior where that fallback is required.")
+ #text("Correct the owning project.pp1.yaml requirement and its managed/generated packaging representation without adding a consumer-side custom wheel or disabling the strict wheel-only preparation policy.")
+ #text("Use existing meaningful console coverage plus packaging metadata checks to verify both the default readline path and supported fallback/unavailable cases. Establish the intended platform/extra qualification in the produced Requires-Dist metadata.")
+ #text("Publish an ordinary corrected compatible Compmake release, then verify its immutable wheel metadata and the same affected native wheel-only dependency closure through normal installed tools. Merely changing the source or handling the diagnostic better does not satisfy the release prerequisite.")
+ #text("Keep the PEP508 native resolver limitation OPS-166 explicit if target/extra markers are selected as part of the contract; do not treat a marker in source as proof of target-aware closure when the installed resolver ignores it.")
+ #text("No deletions, forced board binding, speculative source repairs, custom patched artifacts or bypasses are authorized by this tracking task.")

=== Final source-CI follow-through <audit:compmake-pyreadline-final-source-ci>

#text("Final authoritative PR246 head70f8558e1165c2e5b778964292d7acdd24f1888f, pipeline4789 job9198 remains failed at pre-circle-tests. All58 preparation controls pass, then actual wheel_resolve child1 correctly reports no_matching_distribution (287stderr bytes; no signal/timeout/overflow); cleanup is verified. Generator/canonical execution and source nose2 did not run. All five native artifacts match exact source/tree and acquired body hashes. Private pip streams are destroyed by the privacy contract: Compmake operand/source attribution remains the separate read-only replay and published-wheel proof above, not an inferred raw final-CI message.")

#text("Safe authoritative follow-through receipt: /Volumes/work3/zupermind/z7-stage-lupa/zuper-utils-build-v7.worktree.OPS-144.z7-stage-v7-2610-OPS-144-source-ci-correction/tmp/source-ci-correction/final-source-ci-followthrough.safe.json")

#link("https://app.circleci.com/pipelines/github/zupermind/zuper-utils-build/4789/workflows/3aeadf35-14de-4950-af70-a31544798a1a/jobs/9198")[Final preparation failure]
