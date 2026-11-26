# Local Flagsmith deployment

The Compose file follows the [upstream v2.295.2 Compose file](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/docker-compose.yml). Flagsmith v2.295.2 was the latest upstream open-source release on 2026-11-26. [GitHub release](https://github.com/Flagsmith/flagsmith/releases/tag/v2.295.2)

| Component | Pin |
| --- | --- |
| Flagsmith image | `docker.io/flagsmith/flagsmith:2.295.2@sha256:48905c664152d8ae2c843ec9cee72ff197e7caff6e91b959bb851a235915ea35` |
| Flagsmith Linux amd64 manifest | `sha256:16d82ad77dce8f2a9b122c6bd54a87e38fc535f47ccdfc669a61e7664db7d9c6` |
| Postgres image | `docker.io/library/postgres:15.5-alpine@sha256:934be6ae0a5bce0f607a5edc437e6bd606c074e595c28d4897845d6502823104` |
| `flagsmith-flag-engine` installed in the running API | `11.1.2` |

The Flagsmith image pin uses the multi-platform index digest reported by Docker Hub. [Image tag](https://hub.docker.com/r/flagsmith/flagsmith/tags?name=2.295.2)

The stack binds the Flagsmith port to localhost and keeps Postgres and the task processor inside the Compose network. The setup and shutdown commands are in the [project README](../README.md).
