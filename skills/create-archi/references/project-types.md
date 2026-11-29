# Project types

Used by create-archi Step 2 (classification) and Step 4 (type-specific sections).

## Classification

| Type | Indicators | Key Concerns |
|---|---|---|
| Web Frontend | React/Vue/Angular/Svelte, components, routing, CSS | Components, State, Styling, Routing, API calls |
| Web Backend / API | Express/FastAPI/Gin/Spring, routes, middleware | Endpoints, Database, Auth, Middleware, Errors |
| Full-Stack Web | Both FE and BE in one repo | All of the above + API contracts |
| Desktop App | Electron/Tauri/Qt/GTK/WinForms | Windows, Native APIs, IPC, Cross-platform |
| Mobile App | React Native/Flutter/Swift/Kotlin | Screens, Navigation, Platform APIs, Offline |
| CLI Tool | Main entry, arg parsing, no GUI | Commands, Config, I/O, Exit codes |
| Library/SDK | Public API surface, no main entry | API surface, Versioning, Compatibility |
| Embedded/Firmware | HAL, interrupts, memory-mapped I/O | Hardware, Memory, Real-time, Boot |
| Game | Game loop, rendering, entities | Loop, Rendering, Physics, Input, Assets |
| Data/ML Pipeline | Notebooks, data processing, models | Data flow, Training, Inference, Pipelines |

**Framework/runtime indicators:** `next.config.*`/`nuxt.config.*` (web frontend framework), `electron.*`/`tauri.conf.*` (desktop), `Dockerfile`/`docker-compose.*` (containerized service), `serverless.yml`/`firebase.json` (cloud functions), `startup.s`/`linker.ld` (firmware).

**Source layout signals:** `src/components/` (component-based UI), `src/routes/`/`src/pages/` (web routing), `src/hal/`/`src/drivers/` (hardware abstraction), `src/cmd/`/`cmd/` (CLI), `lib/`/`crates/` (library).

## Type-specific sections

Starting points — adapt names/content to what's actually in the codebase, don't fill in generic placeholders:

- **Web Frontend**: Components & UI Architecture, State Management, Routing, Styling Architecture, API Integration, Internationalization (if applicable)
- **Web Backend/API**: API Design, Request Lifecycle, Database Layer, Authentication & Authorization, Error Handling, Background Jobs (if applicable)
- **Desktop**: Window Management, Native Platform Integration, IPC Architecture (if applicable)
- **Mobile**: Screen/Navigation Architecture, Platform-Specific Code, Offline & Sync Strategy
- **CLI Tool**: Command Structure, Argument Parsing & Validation, I/O & Output Formatting, Exit Code Conventions
- **Library/SDK**: Public API Surface, Versioning & Compatibility Policy, Extension Points
- **Embedded/Firmware**: Hardware Abstraction Layer, Memory Map, Interrupt/Real-Time Model, Boot Sequence
- **Game**: Game Loop & Update Cycle, Rendering Pipeline, Entity/Component Model, Asset Pipeline
- **Data/ML Pipeline**: Data Flow & Storage, Training Pipeline, Inference/Serving Path, Experiment Tracking
