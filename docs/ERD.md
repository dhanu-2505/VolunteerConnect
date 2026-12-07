# VolunteerConnect database ER diagram

```mermaid
erDiagram
    USER ||--o{ EVENT : creates
    USER ||--o{ SIGNUP : makes
    USER ||--o{ AUDIT_LOG : generates
    USER }o--o{ ZONE : "assigned to"
    EVENT ||--o{ SHIFT : contains
    EVENT }o--o{ ZONE : includes
    ZONE ||--o{ SHIFT : schedules
    SHIFT ||--o{ SIGNUP : receives
    SIGNUP ||--o| ATTENDANCE : has
    USER ||--o{ ANNOUNCEMENT : authors
    EVENT ||--o{ ANNOUNCEMENT : may_have
    ZONE ||--o{ ANNOUNCEMENT : may_have

    USER {
        bigint id PK
        varchar username UK
        varchar role
        varchar phone
    }
    ZONE {
        bigint id PK
        varchar name UK
    }
    EVENT {
        bigint id PK
        varchar title
        datetime start_at
        datetime end_at
        bool published
        bool archived
        bigint created_by_id FK
    }
    SHIFT {
        bigint id PK
        bigint event_id FK
        bigint zone_id FK
        varchar title
        datetime start_at
        datetime end_at
        int capacity
        varchar status
    }
    SIGNUP {
        bigint id PK
        bigint volunteer_id FK
        bigint shift_id FK
        varchar status
        datetime registered_at
    }
    ATTENDANCE {
        bigint id PK
        bigint signup_id FK UK
        varchar status
        bigint marked_by_id FK
    }
    ANNOUNCEMENT {
        bigint id PK
        varchar title
        text body
        bigint event_id FK
        bigint zone_id FK
        bigint author_id FK
    }
    AUDIT_LOG {
        bigint id PK
        bigint user_id FK
        varchar action
        varchar entity_type
        bigint entity_id
        varchar result
        datetime timestamp
    }
```
