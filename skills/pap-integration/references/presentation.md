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

All examples show control envelope bodies. Directions refer to the Host and the authenticated Agent. Fields are required unless marked optional. Both sides must negotiate the relevant operation using the core hello `offer` and `want` strings. For example, the Host can offer `artifact.propose` and the Agent can want it, with both advertising `versions.artifact = 2`. Interactive proposals additionally require both sides to advertise `versions.interactiveView = 1`, offer and want `interactiveView.propose`, and hold the corresponding grant. A version in an offer or body does not grant access. A Host may send the independently initiated `presentation.offer` notification only for proposals it is currently authorized to accept from that Agent. Receipt envelopes use `replyTo` for the proposal or status query they answer. Negotiate `presentation.status` separately and check the original proposal scope again before a lookup.

| Type | Direction | Body |
| --- | --- | --- |
| `presentation.offer` | Host → Agent | `offerId`, `desktopId` opaque strings, `desktopEpoch` decimal string, `expiresAt` UTC time. Optional `artifactVersion` integer constrained to 2, optional `interactiveViewVersion` integer constrained to 1 and requiring `artifactVersion`, optional `lightScoreVersion` integer 1 and `targets` array of `{id, ops, parent?}` for ordered actions. Include both action fields together. Each target and parent is an offer-local opaque string and `ops` is an array of permitted action strings. |
| `artifact.propose` | Agent → Host | `offerId`, `proposalId` opaque strings, `artifact` object. For an interactive scene only, include `interactiveViewVersion` integer 1. |
| `presentation.actions` | Agent → Host | `offerId`, `proposalId` opaque strings, `actions` nonempty ordered array of action objects. Requires a separately negotiated `presentation.actions` operation, `versions.lightScore = 1` on both sides and an offer with `lightScoreVersion: 1` and authorized targets. |
| `presentation.status` | Agent → Host | `offerId`, `proposalId` opaque strings for the original proposal. |
| `artifact.receipt` | Host → Agent | `offerId`, `proposalId` opaque strings, `stored`, `presented` booleans, optional `reason` core error code. Final observed delivery result. |
| `presentation.receipt` | Host → Agent | `offerId`, `proposalId` opaque strings, `result` one of `landed`, `interrupted`, `rejected`, `completed` and `total` nonnegative JSON integers. Final ordered action result. |

An offer can accept one proposal of either kind. The Host validates the complete body and current authority before accepting. An exact duplicate resolves to the original operation. Reusing an identity with different content returns `conflict`. A different proposal against an already consumed offer also returns `conflict`. An old presenter with no current authority receives `denied`. An expired target under an otherwise authorized scope returns `conflict`. A malformed body returns `invalid` and an unsupported feature version returns `unsupported`. After a lost reply, query by the original IDs under current authorization. If final evidence is pending return `busy`. If the Host cannot establish the result return `unknown`. Neither response authorizes replay.

`stored` means the complete accepted artifact is durably recoverable. For creation, the Host requires evidence for both the module and the view. For a new view over existing data, the Host requires evidence for the new view. An in-memory renderer may report `presented: true` with `stored: false`. `presented` means the Host confirmed actual native presentation for that proposal. A saved artifact may never appear, or a previously presented view may later close. The receipt is a result for that delivery, independent of the current visible state. The Host can restore an authorized saved view without re-executing any proposal or actions.

## Artifact version 2

`artifact` is a declarative JSON object with integer `version: 2` and a `scene`. A creation contains `module` and `records`. A view over existing data contains `moduleRef`. The forms are mutually exclusive.

| Member | Shape |
| --- | --- |
| `module` | `{id, name, tags, fields}`. The ID is opaque, the name is text, tags are an array of strings, and fields are an array of `{id, name, type}`. |
| `records` | Array of `{id, values}`. Values map field IDs to values of the declared types. IDs are unique within their collection and every value key refers to a field in this module. |
| `moduleRef` | `{moduleId, proposalId}` with opaque IDs. The Host resolves this pair against its authoritative creation receipt, source and store for the offer and checks current access. The Host validates bindings and commits against the exact revision it resolved. If that revision changes before commit, the Host must revalidate the complete view against the new revision or return `conflict`. After acceptance the view follows the same module as its authorized record values change. A name match or a reference from another store cannot qualify. |
| Field types | `text` is a string, `integer` a JSON integer, `number` a finite JSON number, `boolean` a JSON boolean, and `date` a UTC timestamp string. |

In the minimal scene profile below, a scene contains the empty `datasets` array and a `nodes` array. A node has an opaque `id`, a `kind`, and a `bindings` array. A binding `{property, recordId, fieldId}` selects a property and resolves one field of one record in the module. The profile supports `text` nodes with a `text` property bound to a text, number, integer or date field, and `bar` nodes with a `width` property bound to a nonnegative number or integer. A `text` node can instead carry fixed string `text` with empty bindings. It cannot provide both fixed text and a text binding. Allow each property at most once. The Host validates kinds, properties, declared field types, resolved values, IDs, scope and resource limits before creating anything. The Host renders the description with native controls.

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

The chart was saved before a host switch prevented presentation. Its final receipt records both facts.

```json
{"offerId":"offer-chart","proposalId":"chart","stored":true,"presented":false,"reason":"conflict"}
```

A proposal cannot combine an existing module reference with replacement records. The Host returns an `error` body with code `invalid` without changing storage or presentation.

```json
{"offerId":"offer-chart","proposalId":"mixed","artifact":{"version":2,"moduleRef":{"moduleId":"module-a","proposalId":"create"},"records":[],"scene":{"datasets":[],"nodes":[]}}}
```

Reject duplicate JSON keys, unknown scene properties and embedded executable instructions. A known version with a cross-store reference or a revoked grant cannot resolve or expose the referenced data.

## Ordered native actions

Actions are declarative. The minimal profile supports `{op:"point",target}` to point to an offered target and `{op:"zoom",target,scale}` to zoom an offered container by a positive finite JSON number within the Host's authorized bounds. The Host checks every target against the current offer and validates the complete order before any action commits. It applies actions serially and rechecks permission, target identity and relevant parent relationships at each commit.

The Host counts only the contiguous prefix that reached native completion. `landed` requires `completed = total`. `interrupted` means an accepted sequence ended before all actions committed. `rejected` means the Host accepted no action for execution and `completed = 0` for a well-formed but inadmissible sequence. A malformed request returns an error. When delivery is no longer permitted, the Host retains completion evidence locally for authorized reconciliation.

```json
{"offerId":"offer-actions","proposalId":"actions","actions":[{"op":"point","target":"a"},{"op":"point","target":"b"},{"op":"zoom","target":"container","scale":1.5}]}
```

If only the first action lands before the user changes presenter, an authorized status query can return the original result.

```json
{"offerId":"offer-actions","proposalId":"actions","result":"interrupted","completed":1,"total":3}
```

## Compatibility checks

Compare built-in and external Agents under equivalent authorization. Create two views over one module and update one original record. Check that both views resolve the updated value, reconstruction leaves storage unchanged, and cross-store references fail. Exercise an interactive table with and without the version and grant. Confirm that old offers and mixed or executable bodies make no changes. Switch presenter after one of three actions commits, and reconcile the exact count without replay. Disconnect both shared and dedicated desktops, reconnect the original Agent, and verify explicit handback on the shared desktop and independent work queries at the original execution owner.
