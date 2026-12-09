# Automatic Knowledge Mapping

## K0 — corpus and Ground Truth

Open WebUI source revision `a7271532f8a38da46785afcaa7e65f9a45e7d753`
(tag `v0.6.43`). FetchCore baseline
`ff20aa4c6257715a18c6bad9d40d0676ccf26cb9`. The benchmark admission policy
includes `backend/open_webui/*.py`, `backend/open_webui/**/*.py`,
`pyproject.toml`, and
`src/lib/components/notes/NoteEditor.svelte`. The policy is an untracked
operator overlay on a disposable corpus checkout, identically applied to
baseline and candidate. Capture used single-node SolrCloud 9.10.1 and Python
on the same Docker network. No Open WebUI application code was executed.

Engineering question: Which handler is registered for
`POST /api/v1/notes/create` and where does it delegate?

| Ground Truth | Independent source | Baseline |
| --- | --- | --- |
| Application route `POST /api/v1/notes/create` | `backend/open_webui/main.py:1394` and `routers/notes.py:132` | Router-local `POST /create` observed; application route absent |
| Handler `create_new_note` | `routers/notes.py:132–151` | Exact declaration recovered |
| `handled_by` | Decorator at `routers/notes.py:132` and application inclusion above | No canonical edge |
| `NoteTable.insert_new_note` | `models/notes.py:213–233` | Exact declaration recovered |
| Handler calls `NoteTable.insert_new_note` | `routers/notes.py:13–19,145` and `models/notes.py:394` | Import-bound observation; no resolved edge |

Paths abbreviated in the table are relative to `backend/open_webui`. The
router-local path is a negative for application route lookup. GET and POST are
distinct. The creation handler does not call the update method. Authorization,
exception handling, persistence outcomes, and scheduling depend on execution.

Baseline search returned candidates. Two exact lookups found the declarations.
One-hop navigation preserved the call observation. Symbol-seeded graph
navigation returned a partial result with no edges. It could not start from an
HTTP route. Across 203 indexed sources and 1,911 documents, baseline graph
projection contained zero edges. The measured costs are reported below.

The held-out route set was determined before implementation by sorting
non-notes literal routes on SHA-256 of
`fetchcore-267:<METHOD>:<PATH>` and taking the first route per distinct router
until three were selected. Its sealed JSON SHA-256 was
`a096d38bf81c152d17325aaaaef8196dc49480ee0674b72f0e43fe1456e37ddf`.
The direction of M1 was set by the notes case and the comparator evidence.

## K0 — reuse decision

All four shipped comparators ran locally on the same source commit. Their
admission and query policies differ; the indexed counts and costs describe
those runs and are not a throughput ranking.

| Comparator | Observed on the notes case | Decision |
| --- | --- | --- |
| Enola 0.5.6 (Apache-2.0) | `--generate` took 7.18 s and 398 MiB peak RSS. The public facts JSONL identifies the route and handler. The handler fact omits the target method call, and the route fact has the decorator location but no registration source span. | Use as an independent route oracle. The current export cannot supply the complete flow or its required registration provenance. |
| GitNexus 1.6.12 (PolyForm Noncommercial) | `analyze --index-only --skip-fts`, without embeddings, took 30.42 s and 1.54 GiB peak RSS. Its route and call queries returned both links. The call edge reports confidence 0.85 and `import-resolved`; the queried edge and route records omit the call-site and registration spans. | Use as an independent path comparison. Integrating its graph would add another index/runtime and a noncommercial dependency, while still requiring canonical proof of the joins. |
| Codebase Memory MCP 0.12.1 (MIT) | `index_repository --mode fast` took 4.74 s wall, with RSS for the CLI client only. Its search returned both declarations and the isolated client-side `ANY /notes/create` candidate. It did not return the registered backend route or the method join in this query. | Preserve as a separate comparator. Its graph format did not cover the target flow in the measured mode. |
| SCIP with scip-python 0.6.8 (SCIP Apache-2.0, producer MIT) | Produced a 1.3 MiB index in 27.56 s and 1.10 GiB peak RSS. The definition range and the line-145 reference identify the same canonical method symbol. The generic occurrence format lacks a FastAPI registration fact. | Use the occurrence as an independent call oracle. An ingestion path would need a producer, versioned artifact binding, a call-site interpretation and the same framework-specific evidence. Revisit for broader Python type resolution. |
| Existing parsers | Python AST exposes imports, decorators, literal assignments and call syntax directly. Tree-sitter supplies a syntax tree and navigation captures; the required binding and registration are domain-specific. FetchCore already uses AST for Python and Tree-sitter for other languages. | Reuse the current AST, declaration, route and call evidence. Add only bounded application inclusion and exact constructed-receiver resolution. |

The comparators establish the product baseline for reuse. M1 implements only
the extra proof needed by FetchCore's existing model, keeps benchmark
comparators external, and adds no new runtime dependency. In particular, it
uses source provenance for the router registration and the exact imported
receiver rather than treating an external candidate or a score as proof.

Primary implementation references are [Enola Python
tests](https://github.com/enola-labs/enola/tree/v0.5.6/internal/extractors/pythonextractor),
[GitNexus FastAPI
prefixes](https://github.com/nxpatterns/gitnexus/blob/82007f2e9412009afa3fbd35ea6a5f01cd95a7ce/gitnexus/src/core/ingestion/route-extractors/fastapi-router-prefixes.ts),
[Codebase Memory MCP
pipeline](https://github.com/DeusData/codebase-memory-mcp/tree/809b60f7d2a05dfe37e08e0aaaecc489ea7dfb3d/src/pipeline),
[SCIP occurrences](https://github.com/scip-code/scip/blob/adc986ab802468b6eec607ddf26b2aa21e6d32c7/scip.proto)
and [Tree-sitter navigation
captures](https://github.com/tree-sitter/tree-sitter/blob/5556c5629a08c28adb6362a54928c0d051f49ab5/docs/src/4-code-navigation.md).

## M1 and M2 — served maps

M1 answers the question with a single route-selector request. The returned
two-edge path links the composed route to the handler and the observed line-145
call to the canonical method in another file. The registration proof at
`main.py:1394` is hydrated from the same snapshot. The partial result includes
other inconclusive observations. Runtime is explicitly unmeasured.

| Ground Truth reserved before development | Expected handler | Served |
| --- | --- | --- |
| `DELETE /api/v1/chats/{id}/tags` | `delete_tag_by_id_and_tag_name` | Correct, decorator line 1028 |
| `GET /api/v1/files/` | `list_files` | Correct, decorator line 304 |
| `POST /api/v1/models/model/delete` | `delete_model_by_id` | Correct, decorator line 397 |

The held-out oracle verifies route-to-handler identity. The additional
returned calls on these routes were not adjudicated as ground truth.
The notes path recovered 3/3 required entities and 2/2 required edges.
The registered route and both symbols each had the expected source
provenance. The tested negative method and router-local path returned
`source_missing`. A cross-application collision and budget exhaustion are
covered by the contract tests, including app and source qualifiers.

M2 starts at `NoteTable.insert_new_note` and follows
`instantiates` at `models/notes.py:229` to `Note`, then `mapped_to` at
`models/notes.py:27` to the logical table `note`. Its SQLAlchemy base is
proven at `internal/db.py:148`. The two-edge path recovers 3/3 entities and
2/2 links for this storage question. The model passed to `db.add` at line 231
is a separate source observation. The map does not report a committed write,
effective schema, physical database selection, or successful transaction.

The existing rollout requires a matching graph generation after any change
to the active knowledge generation. A Git lifecycle regression compares
full persisted canonical/projected records after create, prefix edit, target
rename, import repair and handler removal. A schema or fingerprint mismatch
requires explicit rebuild. See the [graph contract](../architecture/graph-projection-v1.md)
and the separate [semantic digest decision](../architecture/semantic-corpus-integrity.md).

### Observed costs

| Measurement | Baseline | Candidate |
| --- | ---: | ---: |
| Indexing, including resolution | 4.94 s | 7.19 s |
| Resolution within indexing | 0.12 s | 0.26 s |
| Graph projection build | 0.03 s | 0.07 s |
| Knowledge publication | 4.69 s | 4.77 s |
| Graph publication | 4.47 s | 4.76 s |
| Peak client RSS | 209 MiB | 214 MiB |
| Graph edges, entire admitted scope | 0 | 1,034 |
| Serialized graph projection | 417 B | 1,202,063 B |

The primary route call returned 19,246 response bytes, including
the path, source proof and coverage. Three calls took
55.0, 51.5, 52.9 ms. The baseline returned
4,268 response bytes for its
symbol-seeded graph, with zero edges after the handler had been located.
Baseline `find_symbol` and `get_related` were two distinct calls and
returned the handler and an unresolved call observation. The direct
source reads independently located the decorator, registration and
instance binding. The benchmark does not estimate a tail percentile,
production speedup, ranked retrieval gain, or reduction in an agent's
final task cost.

See the [observed payloads and timings](../../benchmarks/knowledge-mapping/observed.json).

## M3 — separate update flow

The independent query `POST /api/v1/notes/{id}/update` returned the
correct handler and the calls to `Notes.get_note_by_id` and
`Notes.update_note_by_id`. The map reported the source call to `sio.emit`
at line 243 as inconclusive, with no subscriber edge.

The update handler emits `note-events` to the interpolated room
`note:{note.id}` in [routers/notes.py](https://github.com/open-webui/open-webui/blob/a7271532f8a38da46785afcaa7e65f9a45e7d753/backend/open_webui/routers/notes.py#L241-L247).
The server has conditional Socket.IO construction and
[joins the room after access checks](https://github.com/open-webui/open-webui/blob/a7271532f8a38da46785afcaa7e65f9a45e7d753/backend/open_webui/socket/main.py#L380-L408).
The [Svelte editor observes updates](https://github.com/open-webui/open-webui/blob/a7271532f8a38da46785afcaa7e65f9a45e7d753/src/lib/components/notes/NoteEditor.svelte#L162-L168)
through a runtime socket store. The matching literal is source evidence of
publication and subscription. It leaves connection identity, room membership
and actual delivery unresolved. The creation flow has no such continuation.

Decision: defer cross-language event resolution. A literal-only join would
miss room and namespace semantics. An end-to-end exact adapter would require
Svelte and store-binding evidence and a model for conditional server/room
configuration. A runtime trace would answer delivery questions but would
introduce a separate evidence source and instrumentation cost. The next
bounded increment is to represent producer and subscriber observations with
distinct provenance, then prove registry or topology bindings on an
independent corpus before projecting any exact subscriber edge.

## Reproduction

Use the [pinned case list](../../benchmarks/knowledge-mapping/ground-truth.json)
and [admission overlay](../../benchmarks/knowledge-mapping/indexing.yaml).
Copy the overlay into `.fetchcore/indexing.yaml` of a disposable checkout of
the target revision. Start a disposable SolrCloud with both repository
configsets. Run the same
[benchmark runner](../../scripts/experiments/automatic_knowledge_mapping.py)
under baseline and candidate Python imports. Compare runs within the same
network and backend setup. Use a separate output path per run. To prepare the
baseline imports without changing the current checkout, extract `src` from
the pinned FetchCore commit with `git archive`.

```bash
mkdir -p /path/to/scratch/fetchcore-before
git archive ff20aa4c6257715a18c6bad9d40d0676ccf26cb9 src |
  tar -x -C /path/to/scratch/fetchcore-before

PYTHONPATH=/path/to/scratch/fetchcore-before/src \
python scripts/experiments/automatic_knowledge_mapping.py \
  --workspace /path/to/disposable/open-webui \
  --solr-url http://127.0.0.1:28983/solr --output map-before.json

PYTHONPATH=src:. python scripts/experiments/automatic_knowledge_mapping.py \
  --workspace /path/to/disposable/open-webui \
  --solr-url http://127.0.0.1:28983/solr --output map-after.json --mapping
```

The first invocation uses the pinned baseline package. The second uses the
candidate package and checks protocol equivalence over the same live
SDK, CLI, MCP and HTTP binding. Both retain raw timing, payloads and
provenance. Run each comparator separately with its local output directory
and the same corpus SHA. The resource measurements are process peak RSS
and elapsed wall time and do not include the backend server.

## Review follow-up on router registration

FastAPI 0.126.0 included only the routes present at each call to
`include_router`. In the [isolated fixture](../../benchmarks/knowledge-mapping/fastapi-registration-case.py),
HTTP returned 200 for the three routes declared before their respective
inclusions and for the route whose prefix came from `APIRouter(**options)`.
It returned 404 for seven paths that the previous FetchCore revision
`e24121c` had resolved. The corrected resolver recovered the three static
paths and kept the router-local dynamic-prefix declaration as an
inconclusive observation. See the [pinned FastAPI implementation](https://github.com/fastapi/fastapi/blob/0.126.0/fastapi/routing.py#L1398-L1433).

The [separate revalidation artifact](../../benchmarks/knowledge-mapping/registration-revalidation.json)
records the runtime responses and the repeated Open WebUI results. M1, M2,
the three reserved routes, and the independent update flow retained the
same edge IDs and paths. SDK, CLI, MCP, and HTTP returned equivalent maps on
the repeated SolrCloud run. The original benchmark payload and Ground Truth
retain their original bytes.

Run the fixture through FastAPI with the same dependency versions used in
the review. Use the revalidation artifact's `runtime_fixture.paths` for the
paths and expected status codes.

```bash
uv run --no-project --with fastapi==0.126.0 --with httpx==0.28.1 python - <<'PY'
import json
import runpy

from fastapi.testclient import TestClient

root = "benchmarks/knowledge-mapping"
app = runpy.run_path(f"{root}/fastapi-registration-case.py")["app"]
with open(f"{root}/registration-revalidation.json", encoding="utf-8") as report:
    expected = json.load(report)["runtime_fixture"]["paths"]
with TestClient(app) as client:
    statuses = {path: client.get(path).status_code for path in expected}
assert statuses == expected
print(statuses)
PY
```

## Multilingual continuation after #273

The comparison starts at FetchCore `72cc26b`. It preserves the earlier
Ground Truth and SolrCloud captures. The optional configuration is documented
in the [corpus integrity contract](../architecture/semantic-corpus-integrity.md).

| Adjudicated evidence | Master | Candidate |
| --- | ---: | ---: |
| Open WebUI M1/M2 required links | 4/4 | 4/4 in isolated SolrCloud |
| Private corpus, fixed direct-call sample | 12/12 | 12/12 |
| Private corpus, fixed member-call sample | 0/12 | 12/12 |
| Private corpus, route through logical collection | 0/4 | 3/4, including 3/3 supported links |
| Spring PetClinic, public route-to-handler contract case | 0/1 | 1/1 with the adjudicated producer proof |

The private flow is scoped to its Express router. Its deployment prefix is
configured separately. The three recovered links reach the Mongoose model
from the route via the handler and service. The collection is implicit in
the evaluated source. It remains unresolved. An independent fixture verifies
an explicit logical collection and a shadowed receiver without Express.
These adjudicated counts describe the selected cases. They do not estimate
precision across the entire graph. Private cases, source revisions, and raw
results remain in the operator's local audit directory.

### Observed cost and parity

| Corpus | Admitted documents | Canonical acquisition, master → candidate | Serialized graph, master → candidate |
| --- | ---: | ---: | ---: |
| Open WebUI | 1,911 | 7.64 s → 7.12 s | 1.20 MB → 1.20 MB |
| Private corpus | 9,002 | 14.01 s → 40.20 s | 1.21 MB → 1.62 MB |
| Spring PetClinic, native pipeline | 237 | 0.89 s → 1.17 s | 522 B → 522 B |

These are individual local acquisition runs with shared host activity. The
optional compiler process reached 514 MiB peak RSS in the private corpus
run. It was disabled for the public native comparisons, where the corpus
digest and indexing fingerprint matched the master. The Java probe adds the
adjudicated proof separately from the native comparison. For a two-source
target-rename fixture, five acquisition replays had medians of 13 ms on
master and 421 ms with the producer. The optional compiler runs in each
replay. The live test confirms equivalence of the committed incremental
digest and a fresh rebuild.

The isolated Open WebUI comparison preserved the notes map, three reserved
routes, update observations, and SDK/CLI/MCP/HTTP parity. The main response
was 19,246 bytes in both variants. The private candidate also returned equal
maps at all four entry points. Its three calls were 58–65 ms, with three
adjudicated links in 23,231 bytes per response. The baseline returned
`unsupported_capability` for the private route selector. That response has
no comparable evidence density.

SolrCloud knowledge and graph publication took 57/45 s on master and
66/15 s on the candidate for Open WebUI, and 266/115 s versus 30/19 s for the
private corpus. Container and competing-job state varied during the run.
These timings record observed publication cost without a speedup claim.
The separate isolated SolrCloud/Ollama cache test generated one vector for
one edited document and zero vectors for a warm rebuild with identical
inputs, including after a rollback attempt.

For the Java proof, SolrCloud knowledge and graph publication took
1.67/2.26 s on the baseline and 1.02/2.02 s on the adjudicated candidate.
The serialized graph grew from 529 to 1,826 bytes. The three candidate
reads took 36–53 ms and returned the verified edge and anchors in 6,901
bytes per response. The baseline recognized no exact registration.

The default Projection v3 embedding serializer produced identical inputs for
1,911/1,911 Open WebUI documents, 5,825/9,002 private documents, and
237/237 documents in the native PetClinic pipeline. These counts compare
serialized inputs, with the same serializer identity and unchanged document
IDs. The 3,177 changed inputs in the private corpus need fresh vectors if
that semantic configuration is published in hybrid mode. The three-corpus
publication comparison ran in lexical mode.

On Spring PetClinic, the [reproducible public contract probe](../../scripts/experiments/java_route_contract.py)
uses the existing Java extractor and an independently checked annotation.
It projects and hydrates a v2 route with the same canonical contracts.
The repository call remains observed because the target depends on inherited
Spring Data declarations and a Java analysis classpath. The probe exercises
237 canonical documents and adds one adjudicated edge. Automated SCIP/Java
ingestion and Spring/JPA resolution remain unvalidated.

The private async audit found BullMQ queue and worker constructions with
both literal and computed names, and Redis settings supplied by the
environment. The source audit found one matching literal queue and worker
name and four constructor names that it could not resolve locally. Redis
connection and namespace identity across processes remain unresolved, as
does successful delivery. M3 therefore remains partial in both the private
corpus and Open WebUI.

The external coding-agent trial used the pinned public Open WebUI revision
and the existing map capture. Both arms recovered the six graded fields for
the notes-storage question. Direct exploration performed three shell calls
and reported 110,491 input tokens. Map-assisted exploration performed two
and reported 85,586 input tokens. The token counts include repeated model input
and cache reads. This single paired trial measures the question in the given
setup. Separately, retrievalgate recovered both expected links in each of the
route and storage scenarios on the same captured map.

For the isolated backend check, set `FETCHCORE_TEST_TYPESCRIPT_COMPILER`
to the path of the existing compiler and
`FETCHCORE_GRAPH_TEST_SOLR_URL` to a disposable SolrCloud with the knowledge
and graph configsets. Run `tests/integration/test_multilingual_graph_live.py`.
The test checks SDK, CLI, MCP and HTTP parity, rejects an unauthorized
producer composition, and compares the committed incremental semantic digest
with a fresh rebuild after a target changes.

Pass `--solr-url` to the Java contract probe to reproduce its paired
publication and bounded read. It provisions separate benchmark collections
and aliases in the supplied disposable SolrCloud.

## Final acceptance for #267

| Gate | Disposition | Evidence |
| --- | --- | --- |
| Optional TypeScript acquisition and shared composition | Delivered | The fixed private sample still resolves 12/12 direct and 12/12 member calls. Indexing and serving validate the same fingerprint. The structural CI job verifies the external TypeScript 5.9.3 tarball against a pinned SHA-512, checks the compiler version, and requires the producer tests to run. |
| Mutations, shadowing, ambiguous bindings, and route collisions | Implementation defects corrected | Visible property writes, method replacement, aliases, computed targets, and competing registrations block exact links where proof is lost. Express binds the callback at its source span. One previously emitted model-use edge in the private corpus now reports `observed_mutation` and is excluded from traversal. Independently bound homonyms keep their evidence. |
| Private Express router → handler → service → model | Delivered | The isolated SolrCloud rerun returned all 3 adjudicated links across SDK, CLI, MCP, and HTTP. This covers 3/4 links in the complete Ground Truth. The public Open WebUI M1/M2 and reserved routes also pass. |
| Effective Express application mount and deployment URL | Static-analysis limit | The private source joins its router path to a configuration-driven mount. A source fallback is conditional evidence. The stored route is relative to its router, and the selector requires that scope. Effective scheme, authority and proxy path depend on deployment. |
| Fourth private link to the implicit Mongoose collection | Static-analysis limit | The admitted model factory and schema provide no explicit collection. With the pinned Mongoose build, the same model input resolves to distinct logical names under different configurations. The graph preserves the model and leaves the collection relationship unresolved. |
| Explicit collection in a real held-out corpus | Delivered | The pinned Reload Backend user model maps to `users`. The separately held-out green-gis-server map model maps to `maps`. Both use their original CommonJS sources. Mongoose and SQLAlchemy storage acquisition also pass their independent framework tests. |
| Java extensibility | Delivered at the contract boundary | The Spring PetClinic rerun published and hydrated the adjudicated v2 route in isolated SolrCloud. The inherited repository call remains a source observation. |
| M3 async flow | Static-analysis limit | The private audit found one matching literal queue/worker name and four unresolved constructor names. Effective Redis connection and namespace identity are configuration-dependent. Open WebUI still preserves its emit observation. |
| Semantic digest, incremental equivalence and costs | Delivered | The isolated test checks four-interface parity, verifies changed-target sync against rebuild, and exercises legacy digest compatibility. The measurements below retain the cost of compiler restart and changed embedding inputs. |

### Concrete limits and real explicit cases

The admitted private lock names Mongoose 8.24.2 and Express 5.1.0. The source
review found 31 Mongoose model calls and zero literal `collection` options
or pluralizer calls in the reviewed JavaScript. The adjudicated factory's
model argument was verified against the pinned source. Running that same
model input in isolated Mongoose instances, without connecting to MongoDB,
produced different names with the library default, disabled pluralization,
and a custom pluralizer. A plugin changed the schema-derived name. The third
model argument took precedence over the schema option. The test used local
library binaries and a separate fixture. It exercised configuration
alternatives with the actual version and left the deployed choice unresolved.
See the [pinned model implementation](https://github.com/Automattic/mongoose/blob/8.24.2/lib/mongoose.js#L634-L680)
and [collection-name helper](https://github.com/Automattic/mongoose/blob/8.24.2/lib/utils.js).

The Express fixture mounted the same router leaf on two different prefixes.
For both configurations, the current path returned HTTP 200, the alternate
path returned 404, and `req.route.path` stayed constant while `req.baseUrl`
changed. An application registration thus needs evidence for its mount.
A deployed URL needs additional evidence for ingress, protocol and host.
See the [Express request API](https://expressjs.com/en/5x/api/request/).

The [Reload Backend source](https://github.com/Project-Reload/Reload-Backend/blob/a0a35e799231e49749809902cc7839348dbc0896/model/user.js#L17-L24)
established the supported CommonJS form. The separate held-out
[green-gis-server source](https://github.com/shengzheng1981/green-gis-server/blob/ae09f799b610b92fbfdcecc57f31e25cf484092a/models/map.js#L15-L20)
uses a local Schema alias. To reproduce the held-out check, materialize that
revision with `models/` present, authorize the repository with the compiler
configuration above, and run the canonical indexer and graph projector.
The expected result is one `mapped_to` edge at line 19 in
`models/map.js`, with collection `maps` and the schema anchor in the same file.

### Cost and regression rerun

The private 9,002-document acquisition took 20.20 s in the profiled run.
The isolated compiler invocation accounted for 4.31 s including startup,
transfer and analysis. Observed peak RSS was 530 MiB for the largest child
and 201 MiB for the Python process. Five two-source sync rehearsals had a
median of 273 ms, with 261 ms in compiler invocations. Each sync created one
compiler process. These measurements describe the tested cases and host load.

The private isolated SolrCloud pair took 13.95/10.10 s on master and
16.04/16.23 s on the candidate for knowledge/graph publication. Three
candidate route reads took 44–49 ms and returned the adjudicated links
in 23,231 bytes each. The baseline reported the selector as unavailable.
Open WebUI kept 1,034 graph edges and the 19,246-byte notes map with parity
across all four interfaces. Java again recovered its one adjudicated link
on SolrCloud, with three reads of 30–38 ms.

With the same Projection v3 serializer, 5,823/9,002 private inputs matched
master and 8,934/9,002 matched the earlier PR revision. The 68 differences
against the earlier PR revision are changed embedding inputs even though
the document IDs match. No compiler-lifecycle or embedding optimization
was added in this pass.

Retrievalgate again recovered 2/2 links in each public route and storage
scenario. The repeated external public agent trial recovered 6/6 fields
with both direct exploration and the captured map. Direct exploration used
three shell calls and 111,776 input tokens. Map-assisted exploration used
six shell calls and 218,467 input tokens. These results vary across the two
paired trials and support no general token-saving claim.

## K3 consumer efficiency audit

The two historical comparisons explain the apparent reversal in token consumption.
They reused the same four canonical edge IDs across the route and storage
fragments. The first trial gave the model a selected seven-key view of each
fragment. The second gave it both canonical 23-key objects, including 63
inconclusive observations, coverage, diagnostics and budgets. The file grew
3.05×. Both trials answered all six fields, supporting static mapping on
the pinned question and leaving general consumer savings open.

### Historical traces

Both pairs used the public Open WebUI notes question. The direct arms inspected
the pinned checkout with shell tools. The map arms had a local JSON file
and made shell calls. Live FetchCore calls, retrieval latency and a conventional
retrieval arm were outside those four sessions.

| Capture | Arm | Shell calls | Shell stdout bytes | Stdout tokens, est. | Model input | Cache reads | Uncached input | Model output |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Short | direct | 3 | 7,621 | 1,965 | 110,491 | 88,832 | 21,659 | 674 |
| Short | map | 2 | 14,788 | 5,410 | 85,586 | 60,544 | 25,042 | 409 |
| Complete | direct | 3 | 9,617 | 2,572 | 111,776 | 82,304 | 29,472 | 676 |
| Complete | map | 6 | 25,511 | 8,453 | 218,467 | 182,528 | 35,939 | 588 |

The short map was 14,359 bytes. The agent first listed the file, examined keys
and ran a pattern search, then read the full file. The complete map was
43,807 bytes. The six calls searched for route and storage strings, printed
ranges 1–90 and 190–370, printed 370–570, searched for table/storage/commit
terms, printed four additional ranges, and isolated 727–759. Lines 370 and
565–570 were reread by the `sed` ranges, in addition to the targeted
search excerpts. The direct arms used one discovery call and two grouped
source inspections. They read route and model excerpts and looked up the
database session/configuration and related declarations. Tool payload totals
above include that complementary exploration.

Compared with direct exploration, the short map reduced summed input
by 24,905 tokens (−22.5%) while reducing cache reads by 28,288. The complete
map increased summed input by 106,691 (+95.5%) and increased cache reads
by 100,224. Uncached input increased in both pairs (+15.6% and +21.9%).
Cache writes and reasoning output were zero in all four summaries. The
original `--ephemeral` captures contain command arguments, stdout and a
turn total. Exact request-level tokens, stage latencies and the final
context size are unavailable for those historical sessions.

### Controlled comparison

Thirty fresh Codex CLI 0.172.0 sessions used `gpt-6.2-sol` with low reasoning
effort. Five blocks used both questions and all three arms, with a seeded
per-block submission order, at most five concurrent sessions and identical
prompt/output contracts within each question except for the arm's permitted
strategy. The external harness presented the same tool schemas and enforced
eight admitted invocations and a cumulative 150,000-byte limit on admitted
MCP tool envelopes. Every session had a 180-second deadline and the same
400-word answer target. Actual attempts include rejected excess calls. The
direct arm used bounded regex and line reads, the conventional arm had search,
exact symbol/relation lookup and bounded source, and the map arm additionally
requested graph acquisition before answering. Tool-only execution and every
admission error were checked against the captured calls.

- Open WebUI `a7271532f8a38da46785afcaa7e65f9a45e7d753` asked how
  `POST /api/v1/notes/create` reaches the logical table and what storage outcome
  requires runtime evidence. Ground truth used `main.py:1394`,
  `routers/notes.py:132–145` and `models/notes.py:26–27,213–233` under
  `backend/open_webui/`. The existing benchmark policy yielded 1,911
  canonical documents and 1,034 projected edges.
- green-gis-server `ae09f799b610b92fbfdcecc57f31e25cf484092a` asked what a
  migration of the Map model must preserve. Ground truth used
  `models/map.js:7–21` for the factory, export, explicit collection, order
  and reference types. Database identity and existing records require
  runtime evidence. A model-source policy yielded 35 canonical documents
  and three projected edges. Direct inspection could access the whole
  pinned checkout in both questions.

FetchCore `40d8773c2f48c4bf1102340f192cd9f3c5cb65f6` served both
revision-pinned snapshots over MCP on an isolated local SolrCloud 9.10.1.
An earlier pilot was invalidated by a queue on the disposable container
and a later attempt by the account usage limit. Both are retained outside
the measured matrix. The replacement SolrCloud instance served the same
payloads on loopback. All 30 measured turns completed. Five additional
fresh map sessions per corpus repeated the question on the compact
adapter. These later sessions form a descriptive comparison across
sequential batches, with naturally varying cache state and query choices.

Quality counts anchored answer fields, checked against pinned source.
A correct logical table with an incorrect citation fails that field.
Omissions preserve a distinction from false links. Each source-backed
fact needs an accurate line. Runtime limits are evaluated as explicit
uncertainty about execution. Density below is the total number of correct
fields divided by 1,000 estimated tokens of model-visible tool output,
including discovery and tool-error messages. This denominator uses
`o200k_base` and is a proxy, since the provider tokenizer is unavailable.

| Corpus | Arm | Correct fields | Complete answers | Input p50 | Cache reads p50 | Uncached p50 | Output p50 | Attempts / successful p50 | Wall p50, s | Fields / k tool-output tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Open WebUI | Direct | 30/30 | 5/5 | 127,271 | 95,488 | 27,541 | 732 | 8 / 8 | 26.2 | 1.8 |
| Open WebUI | Conventional | 25/30 | 0/5 | 157,359 | 127,616 | 30,264 | 1,024 | 9 / 6 | 31.8 | 1.0 |
| Open WebUI | Map | 25/30 | 2/5 | 200,386 | 160,768 | 32,809 | 884 | 8 / 5 | 33.9 | 0.5 |
| Open WebUI | Map, compact | 26/30 | 2/5 | 197,553 | 174,720 | 32,129 | 933 | 8 / 5 | 36.2 | 0.6 |
| green-gis-server | Direct | 30/30 | 5/5 | 119,951 | 72,832 | 25,729 | 482 | 4 / 4 | 21.9 | 4.8 |
| green-gis-server | Conventional | 29/30 | 4/5 | 161,114 | 123,136 | 37,978 | 638 | 5 / 2 | 25.1 | 0.6 |
| green-gis-server | Map | 30/30 | 5/5 | 124,899 | 98,304 | 39,024 | 615 | 4 / 3 | 24.6 | 0.5 |
| green-gis-server | Map, compact | 30/30 | 5/5 | 162,933 | 122,880 | 39,182 | 674 | 5 / 5 | 23.8 | 0.5 |

Each input total sums the prompt sent at every model request, including
the re-fed context. Uncached input is input minus cache reads and may
include previously seen content after a cache miss. Newly delivered tool
output, which can itself repeat evidence, is estimated separately. The rollout also
records reasoning as a subset of output and cache writes separately.
The p50s above are calculated independently. As an example, the first
Open WebUI map session accumulated 161,961 input tokens across six
requests. The input window grew from 23,570 to 32,413 tokens. Its
per-stage accounting is below. Tool-output estimates are assigned to the
completed call stage and generally enter the following request.

| Request | Input window | Cache reads | Uncached input | Output | Tool output after request, est. |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 23,570 | 0 | 23,570 | 64 | 1,051 |
| 2 | 24,695 | 23,424 | 1,271 | 49 | 41 |
| 3 | 24,795 | 24,704 | 91 | 76 | 46 |
| 4 | 24,927 | 24,704 | 223 | 174 | 6,450 |
| 5 | 31,561 | 24,704 | 6,857 | 133 | 709 |
| 6 | 32,413 | 31,616 | 797 | 371 | 0 |

On Open WebUI the conventional arm stopped at the router-local decorator
in 5/5 sessions. It often guessed source around the wrong section of
`main.py` and returned 62 previously read source lines across its five
sessions. The baseline map recovered the registration in 4/5 sessions
and needed complementary code reads for persistence or runtime facts.
In the baseline, 12 of 20 graph attempts failed across the two corpora. Five Open WebUI attempts exceeded the
agent-selected canonical graph budget and four failed schema validation.
The green-gis map typically added the collection link to a question that
the model declaration already answered with one bounded source read. One
green-gis conventional session exhausted its response allowance before
confirming the factory. The agent never selected `get_related` in the
controlled sessions. Its cost below comes from fixed live requests.

The harness rejected eight conventional and six map `search` requests
in Open WebUI before compacting the map. Some were individually above
the entire budget. For example, a two-hit route query produced 295,946
UTF-8 bytes in the MCP text representation on a live probe. Most of the
structured payload came from observations and relationships on the
two candidates. Selecting an evidence subset there would require a
separate contract and relevance comparison. The traces show at least one
printed envelope with both MCP representations in 25 of 40 sessions.
Other calls printed only `structuredContent` or selected excerpts. The client path explains why
the wire byte reduction and model-reported input changes differ.

### Response sizes and lossless change

Five fixed requests per `navigate_graph` specimen ran on each side of the
adapter comparison against the same exact snapshots. The existing
`find_symbol`, `get_related` and `get_source` responses each had five probes
per corpus. Specimens are deliberately
scoped lookups of the same source facts. Useful atoms are individually
traceable items in the fixed response: app mount, handler declaration,
delegation, method declaration, ORM instance, table, session or commit
for Open WebUI, and model, export, collection, order or reference for
green-gis-server. Context and diagnostics stay in the denominator.
Density is useful atoms per 1,000 estimated text tokens. The two
Open WebUI graph fragments share the method declaration and have six
unique facts across their combined payload.

| Corpus / fixed request | Atoms | MCP text bytes p50 | Text tokens p50, est. | Density | Full MCP payload bytes p50 | MCP round trip p50, ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| open-webui/route | 4 | 24,037 → 18,344 | 7,503 → 5,784 | 0.5 → 0.7 | 44,802 → 38,436 | 80.8 → 72.8 |
| open-webui/storage | 3 | 19,766 → 16,181 | 6,854 → 5,549 | 0.4 → 0.5 | 37,864 → 33,794 | 114.4 → 69.6 |
| open-webui/find_symbol | 1 | 2,127 | 649 | 1.5 | 4,046 | 25.8 |
| open-webui/get_related | 2 | 12,209 | 3,505 | 0.6 | 22,636 | 19.0 |
| open-webui/get_source | 4 | 965 | 264 | 15.2 | 2,067 | 3.6 |
| green-gis/storage | 2 | 4,800 → 3,921 | 1,710 → 1,400 | 1.2 → 1.4 | 9,244 → 8,244 | 69.5 → 82.4 |
| green-gis/find_symbol | 1 | 1,964 | 568 | 1.8 | 3,716 | 25.7 |
| green-gis/get_related | 1 | 3,626 | 1,000 | 1.0 | 6,712 | 28.2 |
| green-gis/get_source | 5 | 638 | 202 | 24.8 | 1,391 | 4.2 |

The change makes the textual JSON of MCP `navigate_graph` compact and
keeps both protocol representations. All 15 paired live responses matched
after JSON decoding, ignoring the backend's live query time. The response
schema, canonical IDs, spans, source references, checksums, path structure,
fields, coverage, errors, diagnostics and limits were preserved. Every
fixed probe took the same number of requests and returned the same links.
Across the three specimens, the text estimate fell by 18.1–22.9% and the
MCP payload fell by 10.7–14.2%. Encoding both representations, as some
agents did, reduced the token estimate by 13.1–16.8%. Round-trip variations
had both directions across the two corpora, so the byte reduction supports
no causal latency claim.

The model sessions after compacting the fallback showed a small decrease
in Open WebUI median total input (−1.4%) and an increase in green-gis-server
(+30.5%). Uncached medians changed by −2.1% and +0.4%, respectively.
Answer coverage held or improved by one field in this sample, with
remaining errors in graph request formation, route anchoring and source
line citation. The fixed payload comparison isolates the code change.
The model sessions reflect the full consumer trajectory, including
query formation, selected budgets, supplemental source reads, cache
reuse and choices about rendering tool responses.

K3 supports the bounded, opt-in map as one acquisition path for exact
structural evidence. The historical reversal comes from the experimental
design, cache accounting and consumer exploration. The FetchCore
deficiency verified here is the avoidable indentation of the MCP graph
text. The compact fallback addresses that deficiency while preserving the
full evidence contract. Results from two fixed engineering questions
support a scoped transport improvement and leave general agent token
savings open. The multilingual acquisition remains scoped to its
separately adjudicated acceptance evidence.

The retained run bundle contains the original command/stdout traces and
map hashes, 40 Codex turn logs, per-request context and token accounting,
MCP request/response records, both pinned questions, citation checks and
the paired transport report. Its primary indexes are
`analysis/historical.json`, `analysis/matrix.json`, `analysis/transport.json`
and `analysis/summary.json`.

The [SolrCloud evidence-efficiency baseline](results/evidence-context-yield.md)
reuses these fixed payload and consumer observations alongside current
read-only operation costs. It keeps path/edge recovery and ranked-span
ContextYield tied to their respective Ground Truth.
