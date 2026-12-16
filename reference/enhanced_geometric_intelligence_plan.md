# Enhanced Geometric Intelligence Plan for CAD Assembly Sequencing

## 1. Executive Recommendation

Integrate the proposed identification approaches into the existing
geometric plan as an **Enhanced Geometric Intelligence Layer**.

Do not mix every technique directly into the geometry engine. Keep
responsibilities separate:

-   **Geometric engine:** establishes physical and geometric truth.
-   **Semantic and identification layer:** provides evidence about what
    a part is and its properties.
-   **Relationship engine:** identifies likely physical connections and
    mating relationships.
-   **Assembly-feasibility engine:** evaluates whether a component can
    be installed along a proposed path.
-   **Sequencing engine:** produces an order that respects confirmed
    dependencies and physical feasibility.
-   **Engineer review:** confirms or corrects inferred information.

The core principle is:

> Geometry determines whether a sequence is physically valid. Semantic
> identification helps explain what a part is and how it may be
> assembled. Unconfirmed predictions must not override geometric truth.

This is a practical direction for improving the existing system without
requiring a complete rewrite.

------------------------------------------------------------------------

## 2. Evaluation of the Nine Proposed Approaches

  -------------------------------------------------------------------------
  Approach          Practical value                   Cost Recommendation
  ----------------- ---------------- --------------------- ----------------
  STEP metadata     Very high                          Low Implement first
  extraction                                               

  Name /            Very high                          Low Implement first
  designation                                              
  parsing                                                  

  B-Rep face        Very high                       Medium Implement
  analysis                                                 

  Mate / joint      Very high                       Medium Implement
  inference                                                

  External BOM /    High                            Medium Implement when
  PLM integration                                          needed; start
                                                           with file import

  Shape similarity  High                            Medium Implement in
                                                           Phase 2

  Classical ML      Medium--High                    Medium After collecting
                                                           labelled data

  Deep learning     Uncertain                    Very high Postpone
                    initially                              

  Vision-language   Useful for                      Medium Optional;
  model             suggestions                            advisory only
  -------------------------------------------------------------------------

### 2.1 STEP Metadata Extraction

**Purpose:** Recover information already embedded in STEP files, where
available.

Potential information includes:

-   Product names and descriptions.
-   Part numbers and revision information.
-   Material information and properties.
-   Custom properties.
-   PMI / GD&T information.
-   Layers and visibility groups.

**Pros**

-   No ML training required.
-   Deterministic and explainable when the source data is explicit.
-   Can provide useful information without complex geometry analysis.
-   May expose material and revision data when exported.

**Cons**

-   Not all STEP files contain metadata.
-   Export behavior varies between CAD applications and STEP schemas.
-   Custom properties may be omitted by exporters.
-   PMI / GD&T support can require additional parser work.

**Recommendation:** Implement early, but treat metadata as optional
evidence. Never assume it is present or complete.

### 2.2 Name and Designation Parsing

**Purpose:** Interpret part names, part numbers and standard
designations.

Examples:

  Part name        Possible identification
  ---------------- -------------------------
  `DIN912_M6x20`   Socket-head cap screw
  `BRG_6205`       Bearing
  `SHAFT_001`      Shaft
  `MTR_01`         Motor
  `PANEL_FRONT`    Front panel

**Pros**

-   Fast and inexpensive.
-   Deterministic when based on explicit naming rules.
-   Easy to explain and configure.
-   Useful for standard components.

**Cons**

-   Naming conventions vary between organizations.
-   Names may be generic, incorrect or inconsistent.
-   A name alone cannot establish the component's assembly function.

**Recommendation:** Use configurable dictionaries and
standard-designation parsers. Preserve the original name and record the
parsing rule that produced each suggestion.

### 2.3 B-Rep Face Analysis

**Purpose:** Analyze actual CAD surfaces and topology instead of relying
only on bounding boxes and volume.

Potential features:

-   Planar, cylindrical, conical, toroidal and spherical surfaces.
-   Through-holes and blind holes.
-   Counterbores and countersinks.
-   Bearing seats.
-   Coaxial features.
-   Mating planes and functional surfaces.

**Pros**

-   Provides richer geometric evidence than bounding-box ratios alone.
-   Supports functional-feature and joint detection.
-   Can work when part names are missing or unhelpful.
-   Produces explainable geometric evidence.

**Cons**

-   More computationally expensive than basic geometry checks.
-   Imported or defective geometry can complicate feature recognition.
-   Small features and tolerance differences can be difficult to handle.
-   A detected feature does not, by itself, establish assembly order.

**Recommendation:** Compute expensive features once per unique prototype
(for example, by `mesh_id`) and cache the results. Validate the approach
against representative CAD files.

### 2.4 Mate and Joint Inference

**Purpose:** Infer likely physical relationships between components.

Potential evidence:

-   Coincident or opposing planar faces.
-   Coaxial cylindrical surfaces.
-   Hole and fastener alignment.
-   Contact and proximity relationships.
-   Bearing--shaft relationships.
-   Door--hinge relationships.

**Pros**

-   Helps identify assembly dependencies.
-   Improves sequencing evidence.
-   Combines geometric features with assembly context.
-   Can be explainable without ML.

**Cons**

-   Proximity does not necessarily mean a real joint.
-   Intersections and imperfect geometry can create false relationships.
-   Tolerances and clearances matter.
-   Final assembled geometry does not always reveal the manufacturing
    process.

**Recommendation:** Store inferred joints separately from
engineer-confirmed joints. Give every inferred relationship evidence,
confidence and confirmation status. Do not automatically turn every
inferred joint into a hard sequencing constraint.

### 2.5 External BOM / PLM Integration

**Purpose:** Enrich CAD components with authoritative business and
engineering records.

Potential information:

-   Part descriptions and classifications.
-   Material and finish.
-   Vendor and manufacturer.
-   Part number and revision.
-   Make-or-buy information.

**Pros**

-   Can provide information that geometry cannot determine.
-   Useful for enterprise workflows.
-   Helps resolve ambiguous or similar-looking components.
-   Supports traceability.

**Cons**

-   Requires integration and maintenance.
-   Part numbers may differ between CAD and BOM exports.
-   PLM / ERP systems have different APIs and data structures.
-   Data quality depends on the source system.

**Recommendation:** Keep CSV/XLSX BOM import and preview as the first
integration. Add direct PLM / ERP connections only when a real customer
workflow requires them. Do not silently apply uncertain matches.

### 2.6 Shape Similarity Retrieval

**Purpose:** Recognize previously seen geometry even when names or
identifiers differ.

Possible fingerprint features:

-   Sorted bounding-box dimensions.
-   Volume and surface area.
-   Principal inertia values.
-   Face-type histograms.
-   Hole and feature measurements.
-   Transform-invariant geometric descriptors.
-   Point-cloud similarity where appropriate.

**Pros**

-   Helps recognize renamed or unnamed components.
-   Reuses previous engineer-confirmed classifications.
-   Can reduce repeated manual review.
-   Supports recognition across projects.

**Cons**

-   Similar shapes may have different functions.
-   Different revisions may have slightly different geometry.
-   Similarity thresholds require calibration.
-   Requires a useful reference library.

**Recommendation:** Start with exact prototype reuse. Add geometric
fingerprints and nearest-neighbor retrieval in a later phase. Treat
similarity as evidence, not proof of identity.

### 2.7 Classical Machine Learning

**Purpose:** Learn classification patterns from text, geometry and
assembly context.

Potential models include:

-   Random Forest.
-   Gradient Boosting.
-   Logistic Regression as a simple baseline.

Potential features include:

-   Text tokens and character n-grams.
-   Geometry measurements.
-   Face-type histograms.
-   Hole counts.
-   Contact-graph degree.
-   Host-volume ratios.
-   Coaxiality and other geometric relationships.

Keep two predictions separate:

1.  **Part type:** bolt, bearing, gear, shaft, bracket, panel, motor,
    etc.
2.  **Assembly role:** the component's role in the assembly or
    sequencing model.

**Pros**

-   Can learn company-specific naming and geometry patterns.
-   Combines several evidence sources.
-   Can improve with engineer-confirmed labels.
-   May reduce repetitive manual classification.

**Cons**

-   Needs correctly labelled examples.
-   Poor labels produce poor predictions.
-   Performance may vary across product families.
-   Requires ongoing evaluation and monitoring.

**Recommendation:** Begin only after enough representative, confirmed
labels exist. Compare against deterministic baselines and evaluate per
class and product family. Use predictions as proposals until validated.

### 2.8 Deep Learning

Potential options include point-cloud networks and B-Rep graph networks.

**Pros**

-   May learn complex geometric patterns.
-   Could support advanced feature recognition.
-   May help with difficult classification tasks when suitable data
    exists.

**Cons**

-   Requires substantial training data and evaluation.
-   Domain shift between CAD families can reduce reliability.
-   Adds dependency, deployment and maintenance costs.
-   Can be excessive for the current problem.

**Recommendation:** Postpone. Consider it only if measured limitations
in simpler methods justify the added complexity. An optional ONNX
Runtime deployment may be preferable to making a heavy ML framework a
core dependency.

### 2.9 Vision-Language Models

**Purpose:** Suggest descriptions or likely categories from rendered CAD
views.

**Pros**

-   Can help engineers understand unnamed parts.
-   Useful for generating review suggestions.
-   Can provide an additional interface for manual investigation.

**Cons**

-   May confidently produce incorrect descriptions.
-   A rendered view can hide important geometry.
-   Results are not deterministic engineering evidence.
-   Cloud use may create privacy, cost and connectivity concerns.

**Recommendation:** Keep VLM output advisory and engineer-confirmed. Do
not use it as authoritative part identity, material data, joint evidence
or collision truth.

------------------------------------------------------------------------

## 3. Additional Geometric Improvements

The nine approaches improve identification and geometric understanding,
but several additional capabilities are important for reliable assembly
sequencing.

### 3.1 Geometry Validation and Healing

Check for:

-   Invalid solids and open shells.
-   Duplicate or problematic faces.
-   Disconnected edges.
-   Small gaps and tolerance inconsistencies.
-   Invalid or incomplete topology.

**Why it matters:** Defective imported geometry can cause incorrect
contact, feature and collision results.

**Recommendation:** Validate imported geometry and report healing
operations. Preserve the original model and avoid silently changing
geometry in ways that affect engineering meaning.

### 3.2 Coordinate System and Transform Validation

Validate:

-   Model units.
-   Local and global coordinate systems.
-   Translation and rotation transforms.
-   Parent-child assembly transforms.
-   Orientation and scale consistency.

**Why it matters:** Incorrect units or transforms can make valid
components appear misplaced and can invalidate downstream collision and
joint calculations.

**Recommendation:** Establish a consistent internal unit system and test
nested assembly transforms.

### 3.3 Multi-Stage Collision Detection

Use a staged approach:

1.  Broad-phase filtering using bounding boxes or spatial indexes.
2.  Narrow-phase geometric interference checks.
3.  Swept-volume or motion-path checks for insertion.
4.  Tolerance-aware evaluation where the source data supports it.

**Why it matters:** A collision-free final arrangement does not prove
that a component can reach that position without passing through another
component.

**Recommendation:** Keep collision results separate from semantic
classifications. Measure missed collisions and false collision reports
against a trusted test set.

### 3.4 Insertion Direction and Accessibility

Evaluate:

-   Candidate insertion directions.
-   Obstructions along the insertion path.
-   Tool and fastener accessibility.
-   Whether another component blocks installation.
-   Temporary support or process constraints when known.

**Why it matters:** A sequence can be geometrically valid in the final
state but impossible to execute in practice.

**Recommendation:** Treat insertion direction and accessibility as
assembly-feasibility evidence. Do not claim that geometry alone can
infer every manufacturing or human assembly constraint.

### 3.5 Tolerance and Clearance Analysis

Evaluate, where data is available:

-   Geometric tolerances.
-   Hole and shaft fit.
-   Assembly clearance.
-   Numerical precision and modeling tolerances.

**Why it matters:** Exact geometric intersection tests can produce
misleading results when real parts are designed with clearances or
tolerances.

**Recommendation:** Distinguish modeling tolerance from engineering
tolerance. Do not invent missing fit or tolerance specifications.

------------------------------------------------------------------------

## 4. Keep Three Responsibilities Separate

A critical design requirement is to avoid conflating identification,
geometric relationships and assembly planning.

  -----------------------------------------------------------------------
  Responsibility          Question answered       Example
  ----------------------- ----------------------- -----------------------
  Part identification     What is this component? Bearing

  Geometric relationship  How is it physically    Bearing is coaxial with
                          related to another      shaft
                          component?              

  Assembly planning       In what order can it be Install bearing before
                          installed?              shaft, if supported by
                                                  process and access
                                                  constraints
  -----------------------------------------------------------------------

Knowing that a component is a bolt does not automatically establish when
it should be installed. Knowing that two parts are coaxial does not
prove which one must be installed first.

Assembly planning may require additional evidence about insertion
direction, tool access, tightening sequence, temporary support and
manufacturing process.

------------------------------------------------------------------------

## 5. Recommended Architecture

``` mermaid
flowchart TD
    A[CAD Input: STEP / Assembly / BOM] --> B[Geometry Validation]
    B --> C[Semantic Analysis]
    B --> D[Geometric Analysis]

    C --> C1[Metadata and Properties]
    C --> C2[Name and Designation Parsing]
    C --> C3[BOM / PLM Enrichment]
    C --> C4[Optional Classification]

    D --> D1[B-Rep Face Analysis]
    D --> D2[Feature Recognition]
    D --> D3[Shape Fingerprints]
    D --> D4[Collision and Clearance]

    C1 --> E[Evidence and Classification]
    C2 --> E
    C3 --> E
    C4 --> E
    D1 --> F[Relationship and Joint Inference]
    D2 --> F
    D3 --> E
    D4 --> G[Assembly Feasibility]

    E --> F
    F --> G
    G --> H[Assembly Sequencing Engine]
    H --> I[Engineer Review and Confirmation]
    I --> J[Decision Log and Confirmed Data]
    J -. Future training data .-> C4
```

### Recommended data model

Every classification or inferred relationship should retain its source
and status.

Illustrative classification:

``` json
{
  "partType": "bearing",
  "assemblyRole": "mechanical_component",
  "source": "BREP_FEATURE_ANALYSIS",
  "confidence": 0.94,
  "confirmed": false,
  "evidence": [
    "cylindrical_inner_surface",
    "coaxial_geometry",
    "bearing_seat_match"
  ]
}
```

This is an example of the proposed data structure, not a measured
prediction.

Recommended fields:

  Field            Purpose
  ---------------- -------------------------------------------
  `partType`       Predicted or confirmed component category
  `assemblyRole`   Role used by the sequencing system
  `source`         Origin of the information
  `confidence`     Calibrated confidence, where applicable
  `confirmed`      Whether an engineer has confirmed it
  `evidence`       Reasons supporting the result

Preserve raw source data and avoid replacing confirmed information with
lower-authority predictions.

------------------------------------------------------------------------

## 6. Implementation Priority

  Priority   Capability                                  Decision
  ---------- ------------------------------------------- ----------------
  P0         Geometry validation, transforms and units   Essential
  P0         Collision detection accuracy                Essential
  P1         STEP metadata and name parsing              Implement
  P1         B-Rep face analysis                         Implement
  P1         Mate / joint inference                      Implement
  P1         Insertion direction and accessibility       Implement
  P1         Tolerance and clearance handling            Implement
  P2         BOM / PLM integration                       As needed
  P2         Shape similarity                            Implement
  P3         Classical ML                                Data dependent
  P4         Deep learning / VLM                         Optional

### Phase 1 --- Reliable Deterministic Foundation

1.  Enable and test STEP metadata extraction.
2.  Improve name and standard-designation parsing.
3.  Implement B-Rep face and feature analysis.
4.  Detect useful holes, cylinders, planes and other features.
5.  Improve mate and joint inference.
6.  Add geometry, transform and unit validation.
7.  Improve collision and insertion-path checks.
8.  Store source, evidence, confidence and confirmation status.
9.  Add regression tests against existing sequencing behavior.

**Exit criteria**

-   Better identification than the existing baseline on a representative
    test set.
-   No fabricated material or part information.
-   Inferred relationships remain distinguishable from confirmed
    relationships.
-   No regression in collision detection or sequencing.
-   Measured processing time and memory use.

### Phase 2 --- Recognition and Learning

1.  Implement shape similarity.
2.  Build a reusable reference-part library.
3.  Collect engineer-confirmed classifications and relationships.
4.  Train and evaluate a classical ML baseline.
5.  Evaluate macro-F1, per-class precision and recall, and performance
    by product family.
6.  Consider sequence learning-to-rank only after sufficient correction
    data exists.

**Exit criteria**

-   Improved recognition of renamed or previously seen parts.
-   Measurable improvement over deterministic classification.
-   Reliable confidence calibration.
-   No automatic promotion of unverified predictions.

### Phase 3 --- Advanced AI (Optional)

1.  Explore B-Rep deep-learning segmentation.
2.  Explore point-cloud classification.
3.  Add VLM suggestions for unknown parts if useful.
4.  Consider ONNX deployment if model performance justifies it.

**Exit criteria**

-   Demonstrable improvement over Phase 2.
-   Acceptable runtime and memory consumption.
-   Reliable validation on representative CAD families.
-   No dependency on cloud AI for core geometric correctness.

------------------------------------------------------------------------

## 7. Pros and Cons of the Complete Hybrid Approach

  -----------------------------------------------------------------------
  Advantages                          Disadvantages
  ----------------------------------- -----------------------------------
  Combines independent identification More implementation complexity
  signals                             

  Works without ML                    Requires feature engineering

  Explainable classifications and     CAD exporter variability
  relationships                       

  Can identify parts with weak or     Some parts remain geometrically
  missing names                       ambiguous

  Reuses previously identified parts  Requires reference data management

  Improves through engineer feedback  Requires review workflow

  Supports different assembly         Large assemblies require
  families                            performance testing

  Separates physical truth from       Assembly intent cannot always be
  predictions                         inferred from final geometry
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 8. Validation Metrics and Definition of Done

Do not add algorithms without measuring whether they improve the system.

Track at least:

  -----------------------------------------------------------------------
  Dimension                           Measurement
  ----------------------------------- -----------------------------------
  Part identification                 Accuracy, precision, recall and
                                      macro-F1

  Joint detection                     Precision, recall and
                                      false-positive rate

  Collision detection                 Missed collisions and false
                                      collisions

  Assembly sequencing                 Invalid sequence count and
                                      constraint violations

  Insertion feasibility               Failed or obstructed insertion
                                      paths

  Reliability                         Engineer correction and
                                      confirmation rates

  Performance                         Processing time and peak memory

  Regression                          Results against the established
                                      baseline
  -----------------------------------------------------------------------

Use representative test assemblies, including simple parts, complex
assemblies, unnamed components, repeated instances, different CAD
exporters and imperfect imported geometry.

Do not optimize only for average classification accuracy. A model that
performs well on common components but fails on a critical class may
still be unsuitable.

------------------------------------------------------------------------

## 9. Final Recommendation

**Build a reliable engineering identification and geometric feasibility
system first. Add ML only when measured evidence shows it is needed.**

Keep the existing geometric engine as the source of physical truth.

Prioritize:

1.  Geometry validation and collision correctness.
2.  STEP metadata and designation extraction.
3.  B-Rep feature analysis.
4.  Joint and relationship inference.
5.  Insertion direction and accessibility.
6.  Tolerance and clearance handling.
7.  BOM enrichment and shape similarity.
8.  Classical ML after collecting confirmed data.
9.  Deep learning and VLM only as optional enhancements.

The system should ultimately be able to explain:

1.  What is this part?
2.  Which geometric features does it have?
3.  Which other parts does it connect to?
4.  Why must it be assembled before or after another part?
5.  Can it physically be inserted without collision?
6.  Is the proposed sequence practically executable?

If the system can answer these questions reliably and demonstrate that
reliability through testing, it will be a much stronger CAD assembly
sequencing solution.

**Important:** This plan improves the technical path toward reliable
sequencing; it does not guarantee perfect automatic assembly planning.
Some process constraints require engineering or manufacturing knowledge
that may not exist in the CAD geometry.
