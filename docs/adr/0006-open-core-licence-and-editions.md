---
type: ADR
description: Evaluate licensing and edition boundaries before publishing the open core
status: proposed
date: 2026-12-16
---

# ADR-0006: Choose the open core licence and the edition boundary

## Status

Proposed. Prepared 2026-12-16 for step 0.5. Nothing here is decided: the owner's choice and a lawyer's advice are pending. This document is not legal advice.

Sources: R15 and the editions table in [migration plan, section 2](../migration-plan.md#2-принятые-решения), its steps 0.5, 2.4 and 6.10; [MVP specification](../mvp-spec.md).

## Context

- The backend, frontend and infra repositories are public, and each has an Apache-2.0 `LICENSE`.
- The product will have an open core and a paid edition whose code lives in a closed repository (R15). Paid modules load into the same Core process through extension points (step 2.4).
- The plan needs the licence before step 1.1. Paid code must not reach the public repositories before this step is closed.
- No repository has a `NOTICE`, a `CONTRIBUTING` file or a filled-in copyright line. The `LICENSE` appendix still has the `[yyyy] [name of copyright owner]` placeholder.

## Options: Apache-2.0 or AGPL-3.0

| Question | Apache-2.0 | AGPL-3.0 |
|---|---|---|
| Can a competitor run a closed, modified service? | Yes | Not without offering its modified source to the service's remote users ([section 13][agpl]) |
| Can a competitor run an unmodified copy as a service? | Yes | Yes. Section 13 applies to modified versions |
| Source duty when copies are distributed | None. Licence, notices and change marks must be kept ([section 4][apache]) | The whole work is licensed under AGPL, with source ([sections 5 and 6][agpl]) |
| Extra restrictions on recipients | Own terms are allowed for modifications ([section 4][apache]) | Not allowed ([section 10][agpl]) |
| Can the owner ship closed modules with the core? | Yes | Only with rights to all core code, or suitable permission from every other holder |
| Can outside contributions go into the paid edition? | Yes, under the default inbound terms ([section 5][apache]) | Not under AGPL alone. See [contributor terms](#contributor-terms) |
| Patents | Explicit grant, ends on patent litigation ([section 3][apache]) | Explicit grant ([section 11][agpl]) |
| Effect on adoption | Fewest obstacles | Some companies do not accept AGPL. Not measured for our customers |

**Preliminary recommendation of the plan: AGPL-3.0.** It asks operators of modified versions to share their changes, and the owner could sell a separate commercial licence. It does not stop a competitor from hosting the unmodified core. The closed repository, not the licence, protects the paid functions.

Points that hold under either choice:

- **Published versions stay Apache-2.0.** The grant is perpetual and irrevocable ([section 2][apache]). Anyone can fork the last Apache-2.0 commit. A new licence covers only later versions, so the switch commit should be tagged.
- Apache-2.0 code can be included in a GPLv3 work, but not the reverse ([ASF][asf-gpl]). Whether this carries over to AGPL-3.0 in our case is for the lawyer to confirm.
- Neither licence grants trademark rights by default. Name and logo need a separate decision.

If AGPL-3.0 is chosen, the interface must also offer the source to remote users, and the owner must decide whether Infra, shared contracts and the frontend use the same licence.

## Copyright holders

Author names from `git log --all`, 2026-12-16. Counts include merge commits.

| Repository | Author name | Commits | On the current branch |
|---|---|---|---|
| Backend | Aliaksandr Fedaraka | 433 | 413 |
| Backend | Alexander Fedorako | 46 | 46 |
| Backend | fedorakooo | 1 | 1 |
| Frontend | Aliaksandr Fedaraka | 67 | 67 |
| Infra | Aliaksandr Fedaraka | 6 | 6 |

**Question to the owner: are these three names one person?** The spellings are similar, and GitHub lists one account plus two commits it does not link to an account. This is a hint, not proof.

Further questions for the owner and the lawyer:

1. Two backend commits use an address at a company domain. Does an employer or client have rights to any of this code under a contract or by law?
2. 14 backend commit messages name an AI assistant as co-author. Does this affect the owner's rights? Commits without this trailer may also contain generated code.
3. If the names are different people, their Apache-2.0 contributions may already be usable in both editions with notices kept. Written consent is still the clearer route, and step 0.5 requires it.

## Dependency licences

**Method.** Python: every `main` package in the `poetry.lock` files of the four services and two shared libraries, read with `importlib.metadata` from the existing Linux, Python 3.12 environments. npm: the `license` field of `package-lock.json`, non-development entries. Metadata can be wrong; licence files were read only for the flagged packages.

### Python: 228 locked runtime packages

| Licence | Packages |
|---|---|
| MIT | 88 |
| Apache-2.0 | 41 |
| BSD family | 40 |
| Dual or combined permissive (Apache, BSD, MIT, PSF) | 10 |
| ISC | 3 |
| PSF | 3 |
| Unlicense: `email-validator` | 1 |
| MPL-2.0: `certifi`, `tqdm` (with MIT) | 2 |
| LGPL-3.0-or-later: `cysignals` | 1 |
| Apache-2.0 and CNRI-Python: `regex` | 1 |
| NVIDIA packages | 16 |
| No licence in metadata: `cuda-toolkit` and our own `shared-models`, `jwt-handler` | 3 |
| Not installed, so not read | 19 |

All direct runtime dependencies that were read declare permissive licences:

| Licence | Direct dependencies |
|---|---|
| MIT | `langchain`, `langchain-community`, `langchain-google-genai`, `langchain-openai`, `docling`, `types-aiobotocore-s3`, `pydantic`, `pydantic-settings`, `pydantic-ai-slim`, `fastapi`, `redis`, `pyyaml`, `pyjwt`, `sqlalchemy`, `alembic` |
| Apache-2.0 | `aio-pika`, `aioboto3`, `boto3`, `motor`, `pymongo`, `asyncpg`, `bcrypt`, `python-multipart` |
| BSD | `uvicorn`, `httpx`, `websockets`, `dependency-injector` |

The 19 unread packages are 14 NVIDIA CUDA 12 packages (Python 3.14 and later only), `colorama`, `pywin32`, `tzdata`, `httpx2-jsfetch` (other platforms) and the optional `pyotp`.

### npm: 424 locked non-development entries

| Licence | Entries |
|---|---|
| MIT | 335 |
| ISC | 35 |
| Apache-2.0 | 21 |
| BSD-2-Clause, BSD-3-Clause, 0BSD | 14 |
| LGPL-3.0-or-later, alone or combined: `@img/sharp-*` platform binaries | 14 |
| BlueOak-1.0.0: `isexe`, `minimatch` | 2 |
| Python-2.0: `argparse` | 1 |
| CC-BY-4.0: `caniuse-lite` | 1 |
| MIT and ISC: `victory-vendor` | 1 |

### Flagged items

No direct or transitive package declares GPL or AGPL as its own licence, and none declares a non-commercial one. Some wheels bundle LGPL or GPL-with-exception libraries.

| Item | Where it comes from | Apache-2.0 core | AGPL-3.0 core |
|---|---|---|---|
| **NVIDIA CUDA**, proprietary: 16 installed packages plus `cuda-toolkit` | `docling` → `torch` 2.12.1, CV analysis only | Source is unaffected. An image may contain only the files and uses that [NVIDIA's terms][cuda] allow | **Do not publish the current image until resolved.** AGPL bars further restrictions, and NVIDIA bars use that would subject its SDK to an open source licence. A sole owner is not bound by their own AGPL grant, but recipients may be unable to redistribute the image lawfully |
| `regex`, partly CNRI-Python | `tiktoken`, in CV analysis and interview | Keep notices | **Lawyer to check.** The [CNRI licence][cnri] fixes Virginia law, which may count as a further restriction. This reaches the interview service, not only the CV worker |
| `cysignals`, LGPL-3.0-or-later | `tesserocr`, the OCR extra of `docling` | Allowed with LGPL duties in images | Expected to be compatible |
| `opencv-python`, bundles Qt 5 (LGPL-3.0) and FFmpeg (LGPL-2.1) | `rapidocr` | LGPL duties in images | Expected to be compatible; confirm the LGPL-2.1 part |
| `shapely`, bundles GEOS (LGPL-2.1) | CV analysis | As above | As above |
| `numpy`, `scipy`, bundle libgfortran (GPL-3.0 with GCC exception) | CV analysis | Expected to be allowed by the exception | Expected to be compatible |
| `certifi`, `tqdm`, MPL-2.0 | Several services | Keep their source available ([section 3.2][mpl]) | AGPL-3.0 is a named Secondary License ([section 1.12][mpl]) |
| `@img/sharp-*`, LGPL-3.0-or-later | Optional dependency of `next` | LGPL duties in the frontend image | Expected to be compatible |
| `caniuse-lite`, CC-BY-4.0 data | `next`, `browserslist` | Attribution | Attribution; confirm compatibility if it is shipped |

The paid edition ships the same packages, so the LGPL, MPL and NVIDIA duties apply to it too.

> **2026-12-16:** resolved in the code. The CV worker now locks the CPU build of `torch` and `torchvision`, and neither its lock file nor its image contains NVIDIA packages. The image shrank from 9.44 GB to 2.83 GB. The unit tests and the end-to-end CV analysis pass; quality and speed on real CVs were not compared. The CUDA rows and counts here describe the state before this change.

**Way out for CUDA:** use the CPU build of `torch`. CI records a 9.4 GB analysis image because of CUDA. Whether the CPU build keeps CV quality and speed acceptable was not tested. Alternatives are not publishing this image, or an additional permission for the CUDA libraries, which needs rights to all code. CI currently builds images with `push: false`; whether images were published elsewhere was not checked.

**Not code dependencies, but shipped or required:**

- Docling models: `docling-layout-heron` is marked [Apache-2.0][heron]. `docling-models` is marked [CDLA-Permissive-2.0 and Apache-2.0][models].
- Redis 8 offers a choice of RSALv2, SSPLv1 or AGPLv3 ([licence][redis]). It is a separate process.
- Licences of the PostgreSQL, RabbitMQ, MongoDB, LocalStack, Nginx and Debian image contents, RapidOCR models, Tesseract data and the Geist fonts were not checked.

## Contributor terms

| Option | What it gives the project | Outside code in the paid edition, Apache-2.0 core | Outside code in the paid edition, AGPL-3.0 core |
|---|---|---|---|
| Inbound = outbound | Contribution under the repository licence; GitHub's default ([D.6][github]) | Yes, with notices | No |
| DCO | [Certifies][dco] origin and the right to submit. Grants nothing beyond the project licence | Yes, with notices | No |
| CLA with a sublicensing grant | A separate licence; the contributor keeps ownership. Example: [Apache ICLA, section 2][icla] | Yes | Yes, if the text clearly allows commercial relicensing |
| Copyright assignment | Ownership, where local law allows it | Yes | Yes |
| Inbound Apache-2.0, outbound AGPL-3.0 | Apache-2.0 rights to each contribution | Not applicable | Likely yes, with notices. Less usual, so confirm with the lawyer |

Proposal for discussion: with AGPL-3.0, a CLA, optionally together with a DCO. With Apache-2.0, inbound = outbound plus a DCO is enough. Until terms exist, do not merge outside contributions.

## Edition boundary

Plan section 2 gives the boundary:

- **Open, self-hosted:** one organization, basic interview and report, own LLM key.
- **Paid:** assignments, analytics, own programmes, SSO, audit, cloud version.

"Proposed" follows the plan where it is clear. Where an open question (OQ) is named, the plan is ambiguous and the value is only a suggestion. An opened function cannot be closed again, so the plan advises opening less first.

| MVP function | Spec | Proposed | Open question |
|---|---|---|---|
| Registration, email confirmation, sign-in, password reset | 4.1 | Open | |
| Personal workspace | 1 | Open | OQ1 |
| Switching between workspaces, several organizations per account | 1 | Paid (cloud) | OQ1 |
| Interview by speciality or technology, system template catalogue | 4.1, 4.2 | Open | |
| Interview from a vacancy text | 4.1 | Open | OQ2 |
| Level and language choice | 4.1 | Open | |
| CV upload, analysis and consent | 4.1, 7.2, 7.4 | Open | OQ3 |
| Text interview: timer, reconnection, hint, "I don't know, next" | 4.1, 5 | Open | |
| Report: overall score, topic verdicts, explanations, quotes | 6.1, 6.2 | Open | OQ3 |
| Transcript and history | 4.1 | Open | |
| Sources for weak topics, favourite format | 4.1, 4.2, 6.4 | Open | OQ3 |
| "The score is wrong" complaint | 6.2 | Open | OQ4 |
| Personal progress charts by topic | 4.1 | Open | OQ5 |
| Data export, deletion of a CV, an interview or the account | 4.1, 7.3 | Open | |
| Deletion of inactive accounts, `retention_days` | 7.3 | Open | |
| Separate retention periods for employees who left | 7.3 | Open; periods for paid data belong to the paid modules | OQ6 |
| One organization: create, settings, transfer, delete | 3.2, 4.2 | Open | |
| Invitations and the roles `owner`, `admin`, `member` | 3.2, 4.2 | Open | |
| Self-training inside the organization | 4.2 | Open | OQ7 |
| Organization templates: own text, AI draft, editing, publishing, duration | 4.2 | Paid | OQ2 |
| Assignments, deadlines, attempts, "My assignments", best attempt | 4.2, 6.1 | Paid | |
| Pre-start notice of what the admin will see | 4.2, 6.5 | Paid | |
| Admin access to employees' scores and statuses | 3.2, 6.3 | Paid | |
| Team dashboard and topic gaps | 4.2 | Paid | |
| AI summary of an employee | 4.2, 6.5 | Paid | OQ6 |
| Achievements | 4.2 | Paid | |
| Usage accounting without a limit | 4.1 | Open | |
| Trial, Pro, Team and pilot plans, seats, pools, plan requests | 2, 4.1 | Paid (cloud) | OQ8 |
| `PLATFORM_ADMIN`: plans, pilots, plan requests | 3.1 | Paid (cloud) | OQ8 |
| `PLATFORM_ADMIN`: blocking accounts, reviewing complaints | 3.1 | Open | OQ4 |
| Audit records of security-relevant actions | 3.1, 7.1 | Open: writing. Paid: viewing and export | OQ9 |
| Emails: confirmation, reset, report ready, account deletion, invitation | 8 | Open | |
| Emails: new assignment, 24 hours left, assignment finished | 8 | Paid | OQ6 |
| Emails: pool at 80% and 100%, plan ending | 8 | Paid (cloud) | OQ8 |

SSO is paid in the plan but outside the MVP. The own LLM key and SMTP belong to the open edition and come in step 6.10.

### Open questions on the boundary

1. **OQ1.** "One organization" does not say whether a self-hosted installation also has personal workspaces. Registration always creates one (step 3.2).
2. **OQ2.** "Own programmes" are paid, but step 5.2 puts organization templates into the open `training` module and has no closed-repository mark. The open vacancy interview uses the same draft generator. Is the paid part the generator, or only saving and publishing organization templates?
3. **OQ3.** What is a "basic" interview and report? Are CV analysis, explanations, quotes and sources included? The planned open core layout contains `candidate_profile` and `learning`.
4. **OQ4.** Who receives complaints and blocks accounts on a self-hosted installation, where there is no service team?
5. **OQ5.** "Analytics" is paid. Is personal progress (step 5.14, no closed-repository mark) analytics?
6. **OQ6.** Some paid functions touch open components: the AI worker writes employee summaries, the mail worker sends assignment emails, and step 5.10 protects paid tables. Where does this code live? Step 2.4 describes extension points only for Core, not for the workers or the frontend.
7. **OQ7.** Self-training is off by default, and assignments are paid. Without a different default, members of an open organization cannot start an interview there.
8. **OQ8.** The planned open layout contains `billing`, while step 6.10 runs without Billing. Does its source stay public but disabled, or move to the closed repository?
9. **OQ9.** "Audit" is paid, but `platform/audit` is in the open core and steps 3.2 and 3.3 write audit records there.

Already public under Apache-2.0: the old hiring flow, including employer assessments, organizations and template drafts. It can be reused by anyone, even after step 5.12 removes it.

## Decision

Pending. To be filled in by the owner: licence for each repository, contributor terms, edition table, date.

## Consequences

Once decided:

- `LICENSE`, the README files, package metadata and copyright notices of the three repositories change together, in a tagged commit. This ADR changes none of them.
- AGPL-3.0 makes three things mandatory before publishing: confirmed rights to all code, contributor terms that allow paid use, and a solution for CUDA and `regex`.
- Apache-2.0 avoids the AGPL conflicts but gives no protection against a closed competing service.
- Moving from Apache-2.0 to AGPL-3.0 later stays possible for new versions, but every release before that remains reusable.
- A licence check in CI would keep new dependencies within the chosen rules.

## Needed from the owner

1. Are the three author names one person? If not, obtain written consent.
2. Does any employer or client have rights to the code?
3. Choose Apache-2.0 or AGPL-3.0, for each of the three repositories.
4. Choose the contributor terms.
5. Answer OQ1-OQ9 and approve the edition table.
6. Choose how to handle CUDA: CPU build, no public image, or another route.
7. Name the copyright holder for the notices: a person or a company.
8. Ask a lawyer about: rights and AI-assisted code, closed modules with an AGPL core, CUDA, `regex`, LGPL duties in images, and the CLA text.

## Not verified

- The FSF licence list and GPL FAQ could not be opened (the site refused the requests). Statements marked "expected" and the plug-in analysis therefore need the lawyer's confirmation. The AGPL text was read from the OSI copy.
- The current NVIDIA terms were read online. The copy shipped with the installed packages contains the same open source restriction, but the versions were not compared in full.

[agpl]: https://opensource.org/license/agpl-3-0
[apache]: https://www.apache.org/licenses/LICENSE-2.0
[asf-gpl]: https://www.apache.org/licenses/GPL-compatibility.html
[cnri]: https://spdx.org/licenses/CNRI-Python.html
[cuda]: https://docs.nvidia.com/cuda/eula/index.html
[dco]: https://developercertificate.org/
[github]: https://docs.github.com/en/site-policy/github-terms/github-terms-of-service
[heron]: https://huggingface.co/docling-project/docling-layout-heron
[icla]: https://www.apache.org/licenses/icla.pdf
[models]: https://huggingface.co/docling-project/docling-models
[mpl]: https://www.mozilla.org/en-US/MPL/2.0/
[redis]: https://raw.githubusercontent.com/redis/redis/8.0/LICENSE.txt
