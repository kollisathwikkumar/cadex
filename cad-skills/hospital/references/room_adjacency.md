# Hospital Room Adjacency Rules

## Required Adjacencies

These room pairs MUST be directly adjacent (separated by only wall_thickness):

| Room A             | Room B             | Reason                              |
|--------------------|--------------------|--------------------------------------|
| Reception          | Waiting Area       | Patient flow: arrive → wait          |
| Waiting Area       | OPD                | Patient flow: wait → consult         |
| OPD                | Consultation Rooms | Doctors see patients from OPD        |
| ICU                | Operation Theatre  | Post-surgery intensive care          |
| ICU                | Nursing Station    | Continuous monitoring                |
| Pharmacy           | OPD / Waiting      | Prescription convenience             |
| Diagnostic Lab     | OPD                | Test ordering proximity              |
| X-ray Room         | Diagnostic Lab     | Radiology cluster                    |
| Kitchen            | Ward               | Patient meal delivery                |

## Required Separations

These room pairs MUST NOT be adjacent:

| Room A             | Room B             | Reason                              |
|--------------------|--------------------|--------------------------------------|
| Clean Utility      | Dirty Utility      | Cross-contamination prevention       |
| Admin Office       | ICU / OT           | Admin away from clinical zones       |
| CSSD Dirty Corr.   | CSSD Clean Corr.   | Unidirectional sterilization flow    |
| Morgue             | Waiting Area       | Patient/family sensitivity           |

## Patient Flow Diagram

```
ENTRANCE
    │
    ▼
RECEPTION → WAITING AREA → OPD → CONSULTATION ROOMS
                │                       │
                ▼                       ▼
           PHARMACY              DIAGNOSTIC LAB
                                       │
                                       ▼
                                   X-RAY ROOM

EMERGENCY (separate entrance) → TRIAGE → ICU ↔ OPERATION THEATRE
                                              │
                                              ▼
                                        NURSING STATION
                                         │          │
                                         ▼          ▼
                                   CLEAN UTIL   DIRTY UTIL
                                   (left side)  (right side)
```

## Door Requirements by Zone

| Zone               | Door Type           | Min Width | Notes                    |
|--------------------|---------------------|-----------|--------------------------|
| Patient rooms      | Single leaf         | 1000mm    | Wheelchair accessible    |
| ICU                | Double leaf         | 1500mm    | Gurney access            |
| Operation Theatre  | Double leaf         | 1500mm    | Gurney + equipment       |
| Emergency Room     | Double leaf × 2     | 1500mm    | Two entry points required|
| Scrub Station      | NO DOOR             | —         | Open wet zone            |
| Sterile Corridor   | NO DOOR             | —         | Open passage             |
| Admin / Office     | Single leaf         | 900mm     | Standard                 |
| Restroom           | Single leaf         | 900mm     | Opens into corridor      |
