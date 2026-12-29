# Desktop authority and presentation

A Host grants its current Agent limited authority to present an artifact or perform ordered native actions on a particular desktop. The Host owns the desktop, access checks, and presentation evidence. The execution owner identified by the [work contract](work.md) still owns each work order and its result.

Find [Host authority](#host-authority), [offers and receipts](#offers-and-receipts), [artifacts](#artifact-version-2), or [ordered native actions](#ordered-native-actions).

## Host authority

A desktop has an opaque `desktopId` and a Host-issued decimal `desktopEpoch`, independent of the channel epoch. The Host advances the desktop epoch whenever the active desktop or its presenter changes or a disconnection or revocation makes the current presentation authority invalid. It pins each offer to its authenticated recipient, channel epoch, desktop epoch, authorized targets, and present permissions. Target aliases are local to one offer.

| Trigger | Host transition |
| --- | --- |
| User selects an available Agent on a shared desktop | Keep the desktop and its data, advance its epoch, and grant the selected Agent fresh offers as allowed. |
| Shared presenter disconnects | Invalidate its offers. If the selected policy names an available local fallback, grant that Agent fresh offers on the same desktop. Otherwise the desktop has no active presenter. |
| Dedicated presenter disconnects | Advance the epoch. Keep that desktop associated with its offline Agent and withhold presentation authority from the fallback. The user can select another desktop. |
| Agent reconnects | Authenticate and reconcile in the new channel epoch. Update availability. A shared desktop that has fallen back keeps its current presenter. |
| User explicitly hands back the shared desktop | Verify the current desktop, presenter and epoch and the recipient's current readiness and grant. On success, advance the epoch and begin issuing offers to the restored presenter. A stale or invalid selection makes no change. |
| Presentation capability is revoked | Invalidate affected offers and stop before any remaining action commits. Retain authorized local evidence of what already committed. |

An in-progress action must check authority at its native commit boundary. Detaching an Agent from a desktop leaves authorized actors able to query its independent work. The Host keeps receipt access bound to the identity, operation and scope that produced it, including after handback. A successor Agent cannot inherit the previous Agent's receipt access merely by taking over the desktop.

## Offers and receipts

Examples show control envelope bodies unless an envelope is shown in full. Fields are required unless marked optional. For `artifact.propose`, `presentation.actions`, and `presentation.status`, the Host advertises each served operation in hello `offer` and the Agent requests it in `want`. For the independently initiated `presentation.offer` notification, the Agent advertises `presentation.offer` in its `offer` and the Host lists it in its `want`. The Host may issue an offer only after the notification is negotiated in that direction and only for proposal operations currently negotiated and authorized in the reverse direction. An offer grants no authority beyond the verified scope.

Both sides advertise `versions.artifact = 2` for artifact proposals. For an interactive artifact the Host also lists `interactiveView.propose` in `offer`, the Agent lists it in `want`, and both advertise `versions.interactiveView = 1`. `interactiveView.propose` is an additional negotiation and grant check on the `artifact.propose` envelope. There is no envelope of type `interactiveView.propose`. The offer and proposal must both carry `interactiveViewVersion: 1` for this use. For ordered actions both sides advertise `versions.lightScore = 1`. Receipts inherit the corresponding operation and use `replyTo` for the proposal or status query they answer.

| Type | Direction | Body |
| --- | --- | --- |
| `presentation.offer` | Host → Agent | `offerId`, `desktopId` opaque strings, `desktopEpoch` decimal string, `expiresAt` UTC time. Optional `artifactVersion` integer constrained to 2, optional `interactiveViewVersion` integer constrained to 1 and requiring `artifactVersion`, optional `lightScoreVersion` integer 1 and `targets` array of `{id, ops, ref, revision, parent?}` for ordered actions. Include both action fields together. Each target ID and parent ID is an offer-local opaque string and `ops` is an array of permitted action strings. |
| `artifact.propose` | Agent → Host | `offerId`, `proposalId` opaque strings, `artifact` object. For an interactive scene only, include `interactiveViewVersion` integer 1. |
| `presentation.actions` | Agent → Host | `offerId`, `proposalId` opaque strings, `actions` nonempty ordered array of action objects. Requires a separately negotiated `presentation.actions` operation, `versions.lightScore = 1` on both sides and an offer with `lightScoreVersion: 1` and authorized targets. |
| `presentation.status` | Agent → Host | `offerId`, `proposalId` opaque strings for the original proposal. |
| `artifact.status` | Host → Agent | `offerId`, `proposalId` opaque strings, `stored: true`, `presentation: "unknown"`. Partial evidence that the complete artifact is durably recoverable and native presentation remains unresolved. |
| `artifact.receipt` | Host → Agent | `offerId`, `proposalId` opaque strings, `stored`, `presented` booleans, optional `reason` core error code. Final observed delivery result. |
| `presentation.receipt` | Host → Agent | `offerId`, `proposalId` opaque strings, `result` one of `landed`, `interrupted`, `rejected`, and nonnegative JSON integers `completed` and `total`. Final ordered action result. |

### Proposal identity and admission

A `proposalId` is unique across offers, operation kinds, desktops, stores, and channel epochs for the stable authenticated Host and Agent identities. IDs from another pair are in another namespace. The Host keeps a durable record of the first admitted or finally rejected proposal, associating the original offer, operation, scope, immutable body and evidence. Reserve the ID before storage, native action or other effect. An offer accepts at most one proposal. A proposal ID or consumed offer reused with a different intent returns `conflict` when the caller is authorized to see that record. The original `offerId` in a status query must match the record. Return `unknown` for absent, mismatched or hidden records within an authorized lookup, without exposing metadata.

For fresh attempts, first reject malformed bodies with `invalid`, check negotiated capabilities and versions (`unsupported`), then check current desktop, presenter, channel and operation authority (`denied`). Next check immutable proposal and offer bindings, expiry, revision, and target membership. An expired offer, unoffered alias, or changed or expired target binding returns `conflict` within an otherwise authorized scope. Only after these checks can a well-formed action sequence within current bindings be rejected with a final `presentation.receipt` and `completed: 0`, for example when it requests an unoffered verb on a valid alias or a zoom outside that target's authorized limits. None of these failures starts an effect.

A read-only `presentation.status` requires current status authorization for the original scope but does not require a live original offer or current presenter role. An exact duplicate proposal can return the same evidence after expiry if fresh proposal authority and original-result access both pass. If proposal authority has changed, use status. Handback grants only fresh proposal authority, and current access to the original record is separately required for either path. A new presenter never receives an earlier Agent's record through handback.

### Recover evidence

Commit storage and its evidence in one transaction, or reconcile the original proposal against the authoritative store before marking it stored. Retain accepted proposal keys across restart and offer retirement even while effect evidence is incomplete. Independently record authoritative native evidence when available. A saved module and view can be recovered even when the Host crashed between the native commit and recording visibility. The missing visibility record cannot establish whether native presentation was attempted or occurred.

| Evidence at lookup | Response |
| --- | --- |
| The Host is still within its bounded observation period, and either the original native attempt is running or a specific outstanding evidence source can still resolve it. | Correlated `error` with `{"code":"busy"}`. A later query may check the same proposal. |
| The observation period ended or the evidence source was lost, presentation is unestablished, and complete durable storage is verified. | Correlated `artifact.status` with `stored: true` and `presentation: "unknown"`. An authorized later query can refine this with authoritative evidence. |
| No qualifying storage or final result evidence is available after the observation period or evidence loss. | Correlated `error` with `{"code":"unknown"}`. |
| The Host can establish that the attempt ended and never presented the artifact, for example because an epoch change prevented the native commit, and knows the storage outcome. | Final `artifact.receipt` with `presented: false` and the independently verified `stored` value. |
| The Host has final evidence of both storage and native presentation outcomes. | Final `artifact.receipt` reporting both outcomes. |

A status query and an identical retry are observational once the proposal is accepted. They resolve the original record without rendering, restoring, executing actions, or incurring another charge. All partial and final replies are observations of the original attempt. If the user separately asks to restore a stored view, apply the current access and native presentation rules for that local action. It does not change the original proposal receipt.

`stored` means the complete accepted artifact is durably recoverable. For creation, the Host requires evidence for both the module and the view. For a new view over existing data, the Host requires evidence for the new view. An in-memory renderer may report `presented: true` with `stored: false`. `presented` means the Host confirmed actual native presentation for that proposal. A saved artifact may never appear, or a previously presented view may later close. The receipt is a result for that delivery, independent of the current visible state. The Host can restore an authorized saved view without re-executing any proposal or actions.

## Artifact version 2

`artifact` is a declarative JSON object with integer `version: 2` and a `scene`. A creation contains `module` and `records`. A view over existing data contains `moduleRef`. The forms are mutually exclusive.

| Member | Shape |
| --- | --- |
| `module` | `{id, name, tags, fields}`. The ID is opaque, the name is text, tags are an array of strings, and fields are an array of `{id, name, type}`. |
| `records` | Array of `{id, values}`. Values map field IDs to values of the declared types. IDs are unique within their collection and every value key refers to a field in this module. |
| `moduleRef` | `{moduleId, proposalId}` with opaque IDs. The Host resolves this pair as a creation proposal in the authenticated pair's proposal namespace. It requires authoritative evidence of durable creation of that exact module ID in the authorized store and checks current access. The Host validates bindings and commits against the exact revision it resolved. If that revision changes before commit, the Host must revalidate the complete view against the new revision or return `conflict`. After acceptance the view follows the same module as its authorized record values change. A name match or a reference from another store cannot qualify. |
| Field types | `text` is a string, `integer` a JSON integer, `number` a finite JSON number, `boolean` a JSON boolean, and `date` a UTC timestamp string. |

In the minimal scene profile below, a scene contains the empty `datasets` array and a `nodes` array. Each node has a distinct opaque `id`, a `kind`, and a `bindings` array. A binding `{property, recordId, fieldId}` selects one property from one field on one record in the module.

- A `text` node has either a fixed string `text` and no bindings, or exactly one binding for property `text` and no fixed text. The field type is text, number, integer or date.
- A `bar` node has exactly one binding for property `width` and no fixed properties. The field type is number or integer. The value is a percentage of its native container content width in the inclusive range 0 to 100. For width 40 the filled length is 40% of the content width. Reject an empty binding, non-finite value, or out-of-range value. Do not clamp.

For creation and new-view proposals, every bound record, field definition and concrete value must exist and be authorized. Check actual values as well as declared types before storing or presenting anything. A missing or incompatible value makes the proposal `invalid`. Check the bound revision again at commit. After an authorized edit, all views resolve the new revision. For a missing, incompatible or newly out-of-range value, suppress the affected node or show it as unavailable. An interactive table cell with a missing or incompatible value likewise becomes unavailable. Do not show a previous value, a fabricated zero, or a native action target for unavailable content. A later compatible value may restore rendering under current authority and a fresh action offer.

For `interactiveView` version 1 the scene may include an `interactive` object `{component, version, fields}`. This draft defines component `table` version 1, with `fields` an ordered, nonempty list of distinct authorized field IDs from the same module. It lets the Host render and retain local selection and sorting by record and field ID. The Host validates the component version, data access and binding types before processing the proposal. It stores the declaration and UI state separately from the module. Restoration rechecks access and resolves the current authorized data. Interaction cannot write records, launch work or send anything. Rejected or unsupported interactive descriptions never create a module.

An Agent creates a list item with a progress field.

```json
{
  "offerId":"offer-list",
  "proposalId":"create",
  "artifact":{
    "version":2,
    "module":{"id":"module-a","name":"Tasks","tags":[],"fields":[
      {"id":"title","name":"Title","type":"text"},
      {"id":"progress","name":"Progress","type":"integer"}
    ]},
    "records":[{"id":"row-a","values":{"title":"Review","progress":40}}],
    "scene":{"datasets":[],"nodes":[
      {"id":"label","kind":"text","bindings":[{"property":"text","recordId":"row-a","fieldId":"title"}]}
    ]}
  }
}
```

A second offer authorizes a progress view over that module. The same data change then updates both views.

```json
{
  "offerId":"offer-chart",
  "proposalId":"chart",
  "artifact":{
    "version":2,
    "moduleRef":{"moduleId":"module-a","proposalId":"create"},
    "scene":{"datasets":[],"nodes":[
      {"id":"progress-bar","kind":"bar","bindings":[{"property":"width","recordId":"row-a","fieldId":"progress"}]}
    ]}
  }
}
```

An interactive view can use the same module when its offer and current grant authorize version 1.

```json
{
  "offerId":"offer-table",
  "proposalId":"table",
  "interactiveViewVersion":1,
  "artifact":{
    "version":2,
    "moduleRef":{"moduleId":"module-a","proposalId":"create"},
    "scene":{"datasets":[],"nodes":[],"interactive":{"component":"table","version":1,"fields":["title","progress"]}}
  }
}
```

If storage of the chart succeeds and the renderer's completion callback is still pending within the observation bound, a status query for the original chart returns `error` with `{"code":"busy"}` and `replyTo` set to the query envelope ID. If the Host crashes after storage and native commit but before recording visibility, its journal can still verify the chart's durable storage. After expiry and authorized handback, a `presentation.status` query with `{"offerId":"offer-chart","proposalId":"chart"}` receives the following `artifact.status` body, correlated to the query. The Host cannot establish visibility in this trace.

```json
{"offerId":"offer-chart","proposalId":"chart","stored":true,"presentation":"unknown"}
```

The same query or authorized duplicate cannot start another display or charge. The saved chart remains recoverable under its own permissions. The Host neither sends a final negative receipt based on silence nor starts a second display from the lookup.

In a separate attempt, the Host saved the chart before a presenter switch and has evidence that the switch prevented the native commit. Its final receipt records both facts.

```json
{"offerId":"offer-chart","proposalId":"chart","stored":true,"presented":false,"reason":"conflict"}
```

If an authorized edit removes `progress` from `row-a`, the chart bar and the corresponding cell in the table both become unavailable. The list view can continue to display its independent `title` binding. A fresh chart proposal against this revision is `invalid` until it supplies a valid binding.

A proposal cannot combine an existing module reference with replacement records. The Host returns an `error` body with code `invalid` without changing storage or presentation.

```json
{"offerId":"offer-chart","proposalId":"mixed","artifact":{"version":2,"moduleRef":{"moduleId":"module-a","proposalId":"create"},"records":[],"scene":{"datasets":[],"nodes":[]}}}
```

Reject duplicate JSON keys, unknown scene properties and embedded executable instructions. A known version with a cross-store reference or a revoked grant cannot resolve or expose the referenced data.

## Ordered native actions

### Resolve semantic targets

The Host exposes fresh offer-local aliases only for authorized actionable targets. Each target descriptor carries `id`, nonempty distinct `ops`, decimal `revision`, a semantic `ref`, and optional `parent` naming another alias in the same offer. Use the following closed reference variants. All ID fields are opaque strings.

| `kind` | Other reference fields | Target |
| --- | --- | --- |
| `view` | `proposalId` | The presented view from this authenticated pair's proposal namespace. |
| `node` | `proposalId`, `nodeId` | A node in that proposal's declared scene. |
| `row` | `proposalId`, `recordId` | A visible row in that proposal's interactive table. |

For ordered actions the Host selects one eligible native view instance per offer, according to current user selection and presentation authority. Every target in that offer belongs to that selected instance. If the selection cannot distinguish two open instances of the same saved view, issue no actionable offer until the Host can verify which instance is selected. Application focus or user selection changing to another instance invalidates the old offer. Recheck selection before every native commit. A mid-sequence change preserves the verified committed prefix and interrupts the rest. A new offer and explicit selection are required for the other instance.

The Host verifies access to each referenced proposal, node or row before offering it. It resolves each reference against the current authorized view instance and its actual ancestry, without exposing native handles. Require unique aliases and unique semantic references within an offer, existing parents and acyclic parent relationships. In this profile a row or node target has the corresponding view target as its parent. The parent and child share the current Host-issued target revision for that view. Advance the revision when the underlying data, rendered target identity, ancestry, or authorization changes. The Host pins the alias, semantic reference, native instance, revision, parent and permissions in the offer record. Agents choose aliases by exact semantic reference and submit only the alias. The Host rechecks the binding before acceptance and every native commit. A stale revision or changed parent invalidates the old aliases, even if the native handle or semantic ID still exists. A change after acceptance interrupts the action sequence at the last verified completed action. Issue fresh aliases and a new offer to retarget. Neither side uses sibling order, display labels or shared pointers to select a target.

Actions are declarative. The minimal profile supports `{op:"point",target}` to point to an offered target and `{op:"zoom",target,scale}` to zoom an offered container by a positive finite JSON number within the Host's authorized bounds. The Host checks every target against the current offer and validates the complete order before any action commits. It applies actions serially and rechecks permission, target identity and relevant parent relationships at each commit.

The Host counts only the contiguous prefix that reached native completion. `landed` requires `completed = total`. `interrupted` means an accepted sequence ended before all actions committed. `rejected` means the Host accepted no action for execution and `completed = 0` for a well-formed but inadmissible sequence. A malformed request returns an error. When delivery is no longer permitted, the Host retains completion evidence locally for authorized reconciliation.

```json
{"offerId":"offer-actions","proposalId":"actions","actions":[{"op":"point","target":"a"},{"op":"point","target":"b"},{"op":"zoom","target":"container","scale":1.5}]}
```

If only the first action lands before the user changes presenter, an authorized status query can return the original result.

```json
{"offerId":"offer-actions","proposalId":"actions","result":"interrupted","completed":1,"total":3}
```

## Bidirectional example

Use a verified duplex pair in which the Agent's endpoint ID sorts before the Host's. The Agent dials, and the Host allocates channel `desk-link` and epoch `4`. Set fixture time to `2030-01-01T00:01:00Z` for this exchange. Current grants authorize the operations shown for desktop `desk-1`. Each peer sends its own sequence, beginning at 1. The fixture uses an empty reconciliation round, a window large enough for the trace, and sends the final ACKs within the binding's deadline. The lines below show complete envelopes in send order.

```jsonl
{"v":1,"channel":"desk-link","epoch":"4","seq":"1","id":"h-1","type":"hello","body":{"role":"app","offer":["artifact.propose","interactiveView.propose","presentation.actions","presentation.status"],"want":["presentation.offer"],"maxBytes":4096,"windowBytes":8192,"versions":{"artifact":2,"interactiveView":1,"lightScore":1}}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"1","id":"a-1","type":"hello","body":{"role":"agent","offer":["presentation.offer"],"want":["artifact.propose","interactiveView.propose","presentation.actions","presentation.status"],"maxBytes":4096,"windowBytes":8192,"versions":{"artifact":2,"interactiveView":1,"lightScore":1}}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"2","id":"h-2","type":"sync","body":{"syncId":"host-sync","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[]}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"2","id":"a-2","type":"sync","body":{"syncId":"agent-sync","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[]}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"3","id":"h-3","replyTo":"a-2","type":"ready","body":{"syncId":"agent-sync"}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"3","id":"a-3","replyTo":"h-2","type":"ready","body":{"syncId":"host-sync"}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"4","id":"h-4","type":"presentation.offer","body":{"offerId":"offer-create","desktopId":"desk-1","desktopEpoch":"6","expiresAt":"2030-01-01T00:02:00Z","artifactVersion":2,"interactiveViewVersion":1}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"4","id":"a-4","type":"artifact.propose","body":{"offerId":"offer-create","proposalId":"view-tasks","interactiveViewVersion":1,"artifact":{"version":2,"module":{"id":"tasks","name":"Tasks","tags":[],"fields":[{"id":"title","name":"Title","type":"text"}]},"records":[{"id":"row-1","values":{"title":"Check"}},{"id":"row-2","values":{"title":"Check"}}],"scene":{"datasets":[],"nodes":[],"interactive":{"component":"table","version":1,"fields":["title"]}}}}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"5","id":"h-5","replyTo":"a-4","type":"artifact.receipt","body":{"offerId":"offer-create","proposalId":"view-tasks","stored":true,"presented":true}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"6","id":"h-6","type":"presentation.offer","body":{"offerId":"offer-actions-1","desktopId":"desk-1","desktopEpoch":"6","expiresAt":"2030-01-01T00:02:00Z","lightScoreVersion":1,"targets":[{"id":"view-1","ops":["point"],"ref":{"kind":"view","proposalId":"view-tasks"},"revision":"1"},{"id":"target-a","parent":"view-1","ops":["point"],"ref":{"kind":"row","proposalId":"view-tasks","recordId":"row-1"},"revision":"1"},{"id":"target-b","parent":"view-1","ops":["point"],"ref":{"kind":"row","proposalId":"view-tasks","recordId":"row-2"},"revision":"1"}]}}
```

The Host then commits an authorized local edit to row 2 and advances the target revision. Before the Agent receives a new offer, it uses the old alias for row 2. The Host returns `conflict` without pointing. It offers the current targets in reversed sibling order. The Agent matches the exact semantic reference and uses the new alias for row 2.

```jsonl
{"v":1,"channel":"desk-link","epoch":"4","seq":"5","id":"a-5","type":"presentation.actions","body":{"offerId":"offer-actions-1","proposalId":"point-old","actions":[{"op":"point","target":"target-b"}]}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"7","id":"h-7","replyTo":"a-5","type":"error","body":{"code":"conflict"}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"8","id":"h-8","type":"presentation.offer","body":{"offerId":"offer-actions-2","desktopId":"desk-1","desktopEpoch":"6","expiresAt":"2030-01-01T00:02:00Z","lightScoreVersion":1,"targets":[{"id":"view-2","ops":["point"],"ref":{"kind":"view","proposalId":"view-tasks"},"revision":"2"},{"id":"target-c","parent":"view-2","ops":["point"],"ref":{"kind":"row","proposalId":"view-tasks","recordId":"row-2"},"revision":"2"},{"id":"target-d","parent":"view-2","ops":["point"],"ref":{"kind":"row","proposalId":"view-tasks","recordId":"row-1"},"revision":"2"}]}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"6","id":"a-6","type":"presentation.actions","body":{"offerId":"offer-actions-2","proposalId":"point-current","actions":[{"op":"point","target":"target-c"}]}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"9","id":"h-9","replyTo":"a-6","type":"presentation.receipt","body":{"offerId":"offer-actions-2","proposalId":"point-current","result":"landed","completed":1,"total":1}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"10","id":"h-10","type":"ack","body":{"through":"6","creditBytes":8192}}
{"v":1,"channel":"desk-link","epoch":"4","seq":"7","id":"a-7","type":"ack","body":{"through":"9","creditBytes":8192}}
```

Run the same public envelopes through the built-in queue and external adapter under equivalent fixture grants. Check that only `target-c` commits and resolves to `row-2`. Also rerun with `target-c` moved under another view before the native commit. That invalidates its binding. No action can land on the substituted target. In a separate run, send a well-formed zoom for a current target whose offer permits only point. Expect `rejected` with `completed: 0` and `total: 1`. Repeat the attempted zoom with the same shape on an expired offer and a fresh proposal ID. Expect `conflict` before checking the verb permission.

## Compatibility checks

Compare built-in and external Agents under equivalent authorization. Create two views over one module and update one original record. Check that both views resolve the updated value, reconstruction leaves storage unchanged, and cross-store references fail. Exercise an interactive table with and without the version and grant. Confirm that old offers and mixed or executable bodies make no changes. Switch presenter after one of three actions commits, and reconcile the exact count without replay. Drop the native display callback after durable storage and distinguish pending evidence, unresolved presentation, and a verified negative result. Count native display attempts to confirm that repeated lookups do not start another attempt. Disconnect both shared and dedicated desktops, reconnect the original Agent, and verify explicit handback on the shared desktop and independent work queries at the original execution owner.

Open the same saved view twice with the same semantic row references. Select the first instance and offer only its aliases. After its first action commits, focus the second instance. Verify the original receipt reports one completed action and an interrupted remainder, and that no action landed in the second window. Request a fresh offer for the second instance and verify that only its fresh aliases can be used.
