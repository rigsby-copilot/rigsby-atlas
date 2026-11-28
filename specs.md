# City Explorer — Product & Technical Specification

**Status:** MVP specification  
**Initial geography:** Bengaluru, India  
**Backend:** Python  
**Initial database:** SQLite  
**GPS source:** Android phone  
**Map interface:** Browser-based live map  

**Core principle:** Build a deterministic geospatial data engine first. LLMs, RAG, and agents can be integrated later as independent consumers.

---

## 1. Product Vision

City Explorer is a personal geospatial system that learns where the user travels, how familiar they are with different roads and areas, and uses that history to influence navigation.

The system should do more than find the shortest route.

It should:

- Track roads travelled by the user.
- Measure road familiarity using historical traversal data.
- Visualize explored and unexplored roads.
- Collect GPS data during live rides.
- Recognize frequently travelled routes.
- Detect deviations from familiar routes.
- Guide the user back to a suitable point on a stored route.
- Suggest alternative routes that encourage exploration.
- Support navigation that balances familiarity, road quality, and travel time.

The initial implementation is a single-user system focused on Bengaluru.

## 2. Product Principles

1. **Deterministic core:** GPS ingestion, persistence, map matching, familiarity calculations, route comparison, and route planning must work without an LLM.
2. **Raw data preservation:** Store original GPS observations independently of inferred road traversals.
3. **History is evidence, not certainty:** Traversal count is a proxy for familiarity, not proof that the user knows a road.
4. **No invented map attributes:** Unknown road width, surface, quality, speed, or access information must remain unknown.
5. **Provider independence:** The geospatial engine must not depend on Google Maps, a particular tile provider, an LLM provider, or a vector database.
6. **Separation of concerns:** GPS collection, backend processing, geospatial computation, and map rendering are independent components.
7. **Resilient ingestion:** Temporary network loss must not cause GPS observations to be lost.
8. **User control:** The user explicitly starts and stops ride tracking and chooses the navigation mode.

## 3. Core Features

### 3.1 City Exploration Map

The user should be able to visualize the roads they have travelled and understand how much of the city they have explored.

Requirements:

- Display the road network on an interactive map.
- Colour roads based on historical traversal counts.
- Show traversal count and last-travelled date when a road is selected.
- Distinguish unexplored roads from roads with recorded journeys.
- Display the user's current location when tracking is active.
- Display the current ride's travelled path.
- Support neighbourhood-level exploration summaries when suitable boundary data is available.

#### Road familiarity levels

Initial thresholds:

| Traversals | Familiarity | Colour |
|---|---|---|
| 0 | Unexplored | Grey |
| 1–2 | Encountered | Blue |
| 3–5 | Getting familiar | Yellow |
| 6–9 | Familiar | Orange |
| 10+ | Well known | Green |

These thresholds should be configurable.

The system should preserve:

- Lifetime traversal count.
- Recent traversal count (e.g. last 30 or 90 days).
- Last-travelled timestamp.
- Direction of travel, where supported.

A traversal should represent a journey through a road segment, not an individual GPS observation.

Consecutive GPS observations on the same road must not increment the count repeatedly.

### 3.2 Live GPS Tracking

The user should be able to start a ride using their phone and see their location update on the map in real time.

#### GPS collection

The phone should collect:

- Latitude.
- Longitude.
- Timestamp.
- Horizontal accuracy.
- Speed, when available.
- Heading/bearing, when available.
- Altitude, when available.

The Android application should eventually use Android's location services and a foreground location service to support tracking while the screen is locked.

#### Ride lifecycle

A ride should support the following states:

- `IDLE`
- `RECORDING`
- `PAUSED`
- `STOPPED`
- `UPLOADING`
- `COMPLETED`

Expected behaviour:

1. User presses Start Ride.
2. A new ride session is created.
3. GPS observations begin arriving.
4. Observations are sent to the backend.
5. The backend persists raw observations.
6. The map displays the moving location marker.
7. The current ride path is updated.
8. User presses Stop Ride.
9. Remaining observations are uploaded.
10. The ride is finalized and processed.

#### Offline behaviour

The phone must buffer GPS observations locally when connectivity is unavailable.

When connectivity returns:

- Pending observations are uploaded.
- Every observation has a unique identifier.
- Duplicate uploads must not create duplicate records.
- Original observation timestamps must be preserved.
- The backend must support receiving observations out of order.

The system must not assume that GPS observation time and server receipt time are identical.

### 3.3 Road Map Matching

Raw GPS coordinates must be associated with road segments in the underlying road network.

The system should:

- Identify the most likely road segment for each observation.
- Consider GPS accuracy.
- Consider previous and subsequent observations.
- Preserve direction of travel where possible.
- Avoid counting repeated observations on the same road as separate traversals.
- Handle unmatched observations without inventing a road association.

The initial MVP can use nearest-edge matching.

A later implementation should consider sequence-aware map matching, such as an HMM/Viterbi-based approach, to improve matching across:

- Parallel roads.
- Flyovers.
- Service roads.
- Intersections.
- GPS drift.
- Urban areas with poor GPS reception.

Raw GPS observations must remain available so that matching can be repeated with improved algorithms.

### 3.4 Familiar Route Detection

The system should identify routes that the user repeatedly travels.

A route is represented as an ordered sequence of road-edge identifiers.

The system should:

- Detect recurring road sequences.
- Identify commonly travelled origin-destination patterns where possible.
- Track route frequency.
- Track last-travelled date.
- Support multiple variants of a route.
- Distinguish routes by direction when appropriate.

For example:

A user regularly travels from Home to Office using Route A.

The system should recognize Route A as a familiar route and make it available for future navigation.

A single journey should not automatically establish a familiar route.

Route familiarity should be based on repeated observations and configurable thresholds.

### 3.5 Deviation Detection

The system should detect when the user is no longer following a selected or recognized familiar route.

Example:

1. User starts a ride.
2. The system recognizes a familiar route.
3. User takes a different turn.
4. The system detects that the current road sequence no longer aligns with the stored route.
5. It confirms that the deviation is genuine.
6. It calculates a suitable path back to the familiar route.

Deviation detection must not rely only on straight-line GPS distance.

It should consider:

- Current map-matched road edge.
- Expected road edge in the stored route.
- Progress along the stored route.
- Road-network connectivity.
- GPS accuracy.
- Consecutive observations.
- Temporary stops and GPS noise.

The system should avoid false deviation alerts caused by GPS drift or parallel roads.

A deviation should be confirmed only after sufficient evidence across multiple observations or a configurable confidence threshold.

### 3.6 Familiar Route Re-entry

When a deviation is confirmed, the system should identify an appropriate point on the stored route where the user can rejoin it.

It should not necessarily send the user back to the exact location where they deviated.

Instead:

1. Identify candidate re-entry points further along the stored route.
2. Calculate feasible road-network paths from the current location to those points.
3. Evaluate the candidate paths.
4. Select a suitable re-entry point.
5. Navigate the user to that point.
6. Resume familiar-route tracking once the user rejoins the stored route.

Re-entry decisions should consider:

- Travel time.
- Road distance.
- Road quality, where data is available.
- Road accessibility.
- Direction of travel.
- Whether the candidate point is ahead on the stored route.
- Whether the route is actually reachable.

The system should not choose an unreachable or unsuitable re-entry point simply because it is geographically close.

#### Deviation state machine

    FOLLOWING_FAMILIAR_ROUTE
              |
              | Deviation suspected
              v
    DEVIATION_DETECTED
              |
              | Confirmed deviation
              v
    REENTRY_ROUTE_COMPUTED
              |
              | Re-entry path available
              v
    RETURNING_TO_FAMILIAR_ROUTE
              |
              | User rejoins stored route
              v
    FOLLOWING_FAMILIAR_ROUTE

Additional states:

- `DEVIATION_SUSPECTED`
- `REENTRY_UNAVAILABLE`
- `ROUTE_CANCELLED`
- `USER_CHOSE_ALTERNATIVE`

The system should allow the user to cancel re-entry navigation or intentionally continue on the alternative route.

### 3.7 Navigation Modes

The system should support multiple navigation strategies.

#### Mode 1: Familiar Route

Prefer roads and routes the user frequently travels.

If the user deviates from the selected familiar route, detect the deviation and suggest a suitable re-entry path.

#### Mode 2: Exploration

Prefer roads the user has not travelled or has travelled infrequently.

The system should avoid excessive detours and still respect the destination.

#### Mode 3: Normal Navigation

Find an appropriate route based on travel time, distance, accessibility, and available road information.

#### Mode 4: Familiarity-aware Navigation

Balance familiarity and efficiency.

Prefer familiar roads when the additional travel cost is reasonable, but allow better alternatives when they provide a meaningful improvement.

### 3.8 Road Quality-aware Routing

The system should eventually consider more than distance when selecting routes.

Potential routing attributes:

- Road type.
- Road surface.
- Road width.
- Speed limits.
- Access restrictions.
- Road quality reports.
- Historical travel time.

The routing engine should use available data without assuming missing attributes.

An initial conceptual cost function:

    route_cost(edge) =
        travel_time
        + road_quality_penalty
        + narrow_road_penalty
        + unfamiliarity_penalty

The weights should depend on the selected navigation mode.

For example, exploration mode may reduce the unfamiliarity penalty, while familiar-route mode may increase it.

This is a conceptual model, not a requirement to implement every penalty in the first MVP.

## 4. System Architecture

The geospatial engine is the source of truth.

It should expose deterministic interfaces that can later be consumed by:

- A web application.
- An Android application.
- Rigsby.
- An LLM.
- A RAG system.
- Other automation agents.

Suggested project structure:

    city-explorer/
    │
    ├── ingestion/
    │   ├── gps_stream.py
    │   ├── gpx_importer.py
    │   └── ride_manager.py
    │
    ├── core/
    │   ├── models.py
    │   ├── map_matching.py
    │   ├── familiarity.py
    │   ├── route_memory.py
    │   ├── route_alignment.py
    │   ├── deviation_detector.py
    │   ├── reentry_planner.py
    │   ├── exploration.py
    │   └── routing.py
    │
    ├── storage/
    │   ├── database.py
    │   ├── gps_repository.py
    │   ├── road_repository.py
    │   ├── route_repository.py
    │   └── ride_repository.py
    │
    ├── services/
    │   ├── tracking_service.py
    │   ├── exploration_service.py
    │   ├── familiar_navigation.py
    │   └── routing_service.py
    │
    ├── api/
    │   ├── rides.py
    │   ├── location.py
    │   ├── navigation.py
    │   └── websocket.py
    │
    ├── visualization/
    │   └── live_map/
    │
    ├── intelligence/
    │   └── future LLM and RAG integrations
    │
    ├── tests/
    ├── examples/
    ├── pyproject.toml
    └── README.md

The structure is a proposed target architecture. It does not require implementing every module immediately.

## 5. Data Model

The initial database should support the following entities.

### 5.1 Road Edge

Represents a directed road segment in the road network.

Potential fields:

- `edge_id`
- `source_node`
- `target_node`
- `geometry`
- `length`
- `road_type`
- `surface`
- `width`
- `max_speed`
- `access`
- `metadata`

Optional road attributes must allow null values.

### 5.2 GPS Observation

Represents one raw location observation.

Fields:

- `id`
- `ride_id`
- `latitude`
- `longitude`
- `recorded_at`
- `received_at`
- `accuracy`
- `speed`
- `heading`
- `altitude`
- `device_metadata`

### 5.3 Ride

Represents one tracking session.

Fields:

- `id`
- `started_at`
- `ended_at`
- `status`
- `distance`
- `duration`
- `created_at`

### 5.4 Road Familiarity

Represents the user's historical interaction with a road edge.

Fields:

- `edge_id`
- `traversal_count`
- `recent_traversal_count`
- `last_travelled_at`
- `updated_at`

### 5.5 Route

Represents a recognized or user-selected route.

Fields:

- `id`
- `name`
- `origin`
- `destination`
- `ordered_edge_ids`
- `traversal_count`
- `last_travelled_at`
- `created_at`

### 5.6 Route Traversal

Represents one completed or partial journey along a route.

Fields:

- `id`
- `route_id`
- `ride_id`
- `started_at`
- `ended_at`
- `completion_status`

## 6. API and Communication

The backend should expose interfaces independently of the frontend.

Potential REST endpoints:

    POST   /rides/start
    POST   /rides/{ride_id}/stop
    POST   /rides/{ride_id}/observations
    GET    /rides/{ride_id}
    GET    /rides/{ride_id}/path

    GET    /roads/{edge_id}
    GET    /roads/familiarity

    GET    /routes
    GET    /routes/{route_id}

    POST   /navigation/start
    POST   /navigation/stop
    GET    /navigation/{session_id}

WebSocket:

    /ws/rides/{ride_id}

The WebSocket should deliver live updates such as:

- Current location.
- Current matched road.
- Current ride path.
- Familiarity updates.
- Navigation state.
- Deviation notifications.
- Re-entry instructions.

The exact API contracts should be finalized during implementation.

## 7. Map Visualization

The live map should display:

1. The underlying road network.
2. The user's current GPS location.
3. The path travelled during the current ride.
4. Road familiarity colours.
5. The selected familiar route.
6. The proposed re-entry path when deviation occurs.
7. The destination and re-entry point.

The map-rendering provider must remain replaceable.

The geospatial engine should not depend on the map visualization provider.

OpenStreetMap road data can initially power the road graph. A separate tile provider can be used for rendering the map.

## 8. Suggested Technology Stack

| Component | Initial choice |
|---|---|
| Language | Python |
| Backend API | FastAPI |
| Database | SQLite |
| Geospatial database (later) | PostgreSQL + PostGIS |
| Road network data | OpenStreetMap |
| Road graph processing | OSMnx / NetworkX |
| GPS input | Android location services |
| Live communication | WebSockets |
| Map matching | OSMnx nearest-edge initially |
| Map visualization | Leaflet |
| Map tiles | Replaceable tile provider |
| Testing | pytest |

Technology choices should remain replaceable behind interfaces.

## 9. Privacy and Reliability

Location history is sensitive data.

The system should:

- Obtain explicit permission before collecting location.
- Track only when the user starts a ride.
- Provide an obvious stop control.
- Store location data securely.
- Avoid exposing location history through unauthenticated endpoints.
- Support deleting rides and associated GPS observations.
- Avoid logging precise coordinates unnecessarily.
- Use authenticated communication between phone and backend.
- Handle duplicate and out-of-order uploads.
- Preserve data across temporary network interruptions.

## 10. Implementation Roadmap

### Phase 1 — Deterministic Geospatial Foundation

- Download and cache Bengaluru's road network.
- Parse GPX files.
- Store road edges and GPS observations.
- Map-match GPS points to road edges.
- Calculate directed road traversal counts.
- Visualize road familiarity on a map.
- Add tests for traversal counting and duplicate imports.

**Outcome:** A reliable historical road-familiarity engine.

### Phase 2 — Live GPS Collection

- Build a minimal phone-side GPS collector.
- Implement ride start and stop.
- Stream GPS observations to the Python backend.
- Persist raw observations.
- Implement local buffering and retry.
- Display the live location on a browser map.
- Display the current ride path.

**Outcome:** A working live GPS tracking system.

### Phase 3 — Live Geospatial Processing

- Map-match incoming GPS observations.
- Update road familiarity after valid traversals.
- Handle GPS noise and unmatched points.
- Prevent duplicate traversal counts.
- Reprocess historical GPS observations when necessary.

**Outcome:** The exploration map updates from real rides.

### Phase 4 — Route Memory

- Detect recurring road sequences.
- Store frequently travelled routes.
- Track route frequency and recency.
- Support route selection.
- Distinguish route direction and variants.

**Outcome:** The system can recognize familiar routes.

### Phase 5 — Familiar Route Navigation

- Align the current ride with a stored route.
- Detect deviations.
- Confirm deviations across multiple observations.
- Find suitable re-entry points ahead on the stored route.
- Calculate a road-network path to the re-entry point.
- Display re-entry guidance.
- Resume familiar-route tracking after rejoining.

**Outcome:** The system can guide the user back to a familiar route.

### Phase 6 — Exploration and Quality-aware Routing

- Prefer unexplored roads.
- Add configurable exploration weights.
- Incorporate available road-quality attributes.
- Compare route alternatives.
- Balance travel time, familiarity, and exploration.

**Outcome:** Multiple navigation strategies.

### Phase 7 — Intelligence Layer

Only after the deterministic engine is reliable:

- Add an LLM interface.
- Add RAG for unstructured notes and road reports.
- Allow natural-language navigation requests.
- Let agents call deterministic geospatial services.
- Keep route computation and factual queries grounded in structured data.

**Outcome:** An intelligent interface over a reliable geospatial engine.

## 11. Non-Goals for the Initial MVP

The first version does not need:

- Turn-by-turn voice navigation.
- A full Google Maps replacement.
- Traffic prediction.
- Social sharing.
- Multi-user accounts.
- Real-time road-condition crowdsourcing.
- An LLM-based navigation engine.
- A vector database.
- Complex route recommendation models.

These can be considered after the core system works reliably.

## 12. Definition of Success

The initial project is successful when:

1. The user can import a GPX ride.
2. GPS observations are correctly associated with road segments to a reasonable degree.
3. Road traversal counts are accurate enough to be useful.
4. The map clearly shows road familiarity.
5. The user can start a live ride from their phone.
6. The browser map updates as the user moves.
7. Live GPS observations are persisted and recoverable after network interruptions.
8. The system can recognize a repeatedly travelled route.
9. The system can detect a genuine deviation from that route.
10. The system can calculate and display a suitable re-entry path.

The long-term success criterion is that City Explorer becomes a deterministic, reusable geospatial engine that understands the user's movement history and can power multiple navigation and intelligence experiences.
