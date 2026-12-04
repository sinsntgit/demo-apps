id: {id}
name: {name}
industry: {industry}
domain: {domain}
scope: {scope}
summary: {summary}
purpose: {purpose}
read: {read}
in: Process classification structure; Process ownership and roles; Supporting systems and capabilities; Measures and benchmarks; Value chain stages
out: The text of the APQC framework below category level; Process mining event data; Detailed process flow diagrams (BPMN)
std: apqc | high | {stdhow} | PCF id, category, process group, process, activity
std: bpmn | medium | Where a process needs a flow diagram, link it to a BPMN model. | bpmn:Process
std: scor | medium | Supply chain processes can be cross-referenced to SCOR (plan, source, make, deliver, return). | scor:Process
std: org | low | Organisation units and roles follow the W3C Organization ontology. | org:OrganizationalUnit, org:Role
== Framework | Process classification | The hierarchy of the framework itself.
ProcessFramework | A published process classification, such as an APQC industry PCF, in a given version.
  - name : string !
  - version : string
  - publisher : string
  - industry variant : string | The industry version, such as Consumer Products.
  > has element > ProcessElement * | | element of
ProcessElement | Any numbered element of the framework: a category, process group, process, activity or task.
  - pcf id : string ! | The hierarchical identifier, for example 4.1.2.
  - name : string !
  - level : integer ! | 1 category, 2 process group, 3 process, 4 activity, 5 task.
  - description : string
  - is industry specific : boolean | True when the element exists only in the industry version.
  - hierarchy id : string | The dotted position in this release of the framework, for example 4.1.2; it can change between releases.
ProcessCategory : ProcessElement | A level 1 element: one of the major areas of the enterprise, such as Develop and manage products and services.
ProcessGroup : ProcessElement | A level 2 element: a family of related processes inside a category.
  > in category > ProcessCategory 1 | The category this process group belongs to. | has process group
Process : ProcessElement | A level 3 element: a repeatable set of activities that turns inputs into a result.
  > in group > ProcessGroup 1 | The process group this process belongs to. | has process
  > produces > Deliverable * | | produced by
  > uses input > Deliverable * | | used by
Activity : ProcessElement | A level 4 element: a step within a process.
  > part of process > Process 1 | The process this activity belongs to. | has activity
Task : ProcessElement | A level 5 element: the smallest unit of work described.
  > part of activity > Activity 1 | The activity this task belongs to. | has task
Deliverable | An input or output of a process, such as a demand plan or a purchase order.
  - name : string !
  - description : string
== Ownership | Ownership and roles | Who is responsible for and performs processes.
OrganisationUnit | A department, function or business unit.
  - name : string !
  - code : string
  > part of > OrganisationUnit ? | | has unit
  > owns > Process * | | owned by
Role | A job role that performs or approves work, such as Demand planner or Brand manager.
  - name : string !
  > belongs to > OrganisationUnit ? | | has role
  > performs > Activity * | | performed by
== Enablement | Systems and capabilities | What supports the processes.
System | An application or platform that supports processes, such as an ERP, demand planning or trade promotion system.
  - name : string !
  - vendor : string
  - lifecycle status : string
  > supports > Process * | | supported by
Capability | An ability the business needs, independent of how it is done today.
  - name : string !
  - maturity : integer | A score from 1 (initial) to 5 (optimised).
  > realised by > Process * | | realises
  > enabled by > System * | | enables
== Performance | Measures | How processes are judged and benchmarked.
Measure | A metric used to judge a process, for example order fill rate or cost of the process as a share of revenue.
  - name : string !
  - definition text : string
  - unit : string
  - higher is better : boolean
  > measures > Process * | | measured by
Benchmark | A comparison value for a measure from a peer group or period.
  - value : decimal !
  - peer group : string
  - period : string
  > for measure > Measure 1 | | has benchmark
== ValueChain | Value chain | The stages of the business.
ValueChainStage | A stage of the industry's value chain that groups related processes, such as the way you make or serve, sell and support.
  - name : string !
  - sequence : integer
  > contains > Process * | | in stage
rule: constraint | Level matches the class | A category has level 1, a process group level 2, a process level 3, an activity level 4 and a task level 5. | ProcessCategory, ProcessGroup, Process, Activity, Task
rule: constraint | Hierarchy | A process group is in exactly one category, a process in exactly one process group, an activity in exactly one process and a task in exactly one activity. | ProcessGroup, Process, Activity, Task
uc: Who owns a process | Process excellence lead | Which organisation unit owns each process in a category Deliver physical products? | Process, OrganisationUnit | OrganisationUnit.owns
uc: Systems behind a process | Enterprise architect | Which systems support the processes of demand and supply planning? | Process, System, ValueChainStage | System.supports, ValueChainStage.contains
uc: Benchmark a process | Benchmarking analyst | Which measures judge this process and how do we compare with the peer group? | Process, Measure, Benchmark | Measure.measures, Benchmark.value
uc: Processes of a group | Process excellence lead | Which processes and activities sit under each process group of a category? | ProcessCategory, ProcessGroup, Process, Activity | ProcessGroup.in category, Process.in group, Activity.part of process
