# VocalBridge-Inspired Real-Time Voice & Agent Framework

## Product and Technical Specification

**Document type:** Product requirements + software architecture
specification\
**Version:** 2.0 — Self-hosted / open-weight edition\
**Status:** Implementation blueprint\
**Purpose:** Build an independent, production-oriented platform inspired
by the publicly described capabilities of Vocal Bridge AI.

> **Important scope note:** This is an independent implementation
> specification based on the externally observable product concept and
> capabilities discussed in the analysis. It is not a claim to reproduce
> Vocal Bridge's proprietary source code, internal architecture, models,
> prompts, or undisclosed infrastructure. Use original implementation,
> branding, APIs, and UX.

------------------------------------------------------------------------

# 1. Executive Summary

Build a modular, real-time voice and agent orchestration platform that
allows developers to add natural voice interaction to web, mobile, and
telephony applications while retaining control of their existing LLM
agents, tools, RAG systems, and business logic.

The platform must support three execution modes:

1.  **Cascaded voice:** streaming Speech-to-Text (STT) → agent/LLM →
    Text-to-Speech (TTS).
2.  **Native speech-to-speech:** audio input → real-time audio model →
    audio output.
3.  **Hybrid voice + background reasoning:** a responsive foreground
    voice agent communicates with the user while one or more background
    agents execute slower reasoning, retrieval, and tool workflows.

The system must also provide bidirectional application communication:

-   Agent-to-application actions: update UI, navigate, display results,
    trigger workflows, request confirmation.
-   Application-to-agent events: send user selections, page context,
    form state, application events, and interaction results.

The result should be a developer platform, not just a voice chatbot SDK. The default deployment must run all inference locally using downloadable open-weight models and self-hosted runtimes. No external model-inference APIs are permitted in the default architecture.

## 1.1 Product vision

Provide a provider-agnostic runtime for building voice-enabled
applications and autonomous agents with:

-   Low-latency, streaming conversations.
-   Natural interruption and turn-taking.
-   Pluggable STT, TTS, and speech-to-speech providers.
-   Existing agent integration through HTTP, WebSocket, SDK, and event
    interfaces.
-   Concurrent background task execution.
-   Shared session and conversation state.
-   Bidirectional frontend actions.
-   Telephony support as an extensible channel.
-   Evaluation, tracing, analytics, and production observability.
-   Self-hosted deployment as the default and required operating mode.
-   Fully local model inference with no dependency on external model APIs.
-   Optional adapters for additional locally hosted models.

## 1.2 Primary use cases

-   Voice-enabled enterprise copilots.
-   Customer support and contact-center agents.
-   AI sales and appointment assistants.
-   Voice interfaces for SaaS dashboards.
-   RAG-based knowledge assistants.
-   Voice-controlled workflows and forms.
-   Mobile voice assistants.
-   Outbound and inbound phone agents.
-   Meeting, interview, and conversation analysis through listener mode.
-   Human-in-the-loop agent workflows.

------------------------------------------------------------------------

# 2. Goals, Non-Goals, and Design Principles

## 2.1 Goals

-   Support full-duplex or near-full-duplex audio interaction where the
    selected transport/provider supports it.
-   Keep the user engaged while background reasoning is running.
-   Allow developers to bring their own locally hosted LLMs, agent framework, tools, and
    data sources.
-   Run STT, TTS, speech-to-speech, embeddings, reranking, and LLM inference on infrastructure
    controlled by the platform operator or customer.
-   Support multiple voice providers and switch providers through
    configuration.
-   Expose stable SDKs and APIs.
-   Make every conversation, task, tool call, and audio turn traceable.
-   Provide predictable behavior under interruptions, reconnects,
    retries, and concurrent requests.
-   Protect tenant data and prevent cross-session context leakage.

## 2.2 Non-goals for the initial release

-   Training proprietary foundation speech models.
-   Building a general-purpose LLM from scratch.
-   Replacing LangGraph, CrewAI, or other agent frameworks.
-   Reproducing Vocal Bridge's proprietary implementation.
-   Building a complete CRM or contact-center suite.
-   Supporting every telephony carrier at launch.
-   Guaranteeing a specific latency before benchmarking real providers
    and deployment environments.

## 2.3 Design principles

1.  **Transport is separate from intelligence.** WebRTC, WebSocket,
    telephony, and model-provider connections must be independent
    adapters.
2.  **Voice modes are interchangeable.** Cascaded, native
    speech-to-speech, and hybrid modes share a common session contract.
3.  **The foreground agent is responsive.** It should not block on slow
    tools or long-running workflows.
4.  **Background work is explicit.** Every delegated task has an ID,
    lifecycle, deadline, cancellation behavior, and result event.
5.  **State has one authoritative owner.** Session state must not
    silently diverge across frontend, voice runtime, and agent runtime.
6.  **Events are first-class.** Audio, transcripts, agent messages, tool
    calls, UI actions, and task state changes are observable events.
7.  **Provider lock-in is minimized.** Provider-specific functionality
    is isolated behind adapters and capability declarations.
8.  **Safe by default.** Tool permissions, user confirmation, tenant
    isolation, secrets, and data retention are enforced centrally.

------------------------------------------------------------------------

# 3. System Overview

## 3.1 High-level architecture

``` mermaid
flowchart TB
    U[User: Web / Mobile / Phone] <-->|Audio + Events| C[Client SDK]
    C <-->|WebRTC / WebSocket| G[Realtime Gateway]
    G <--> S[Session Manager]
    G <--> V[Voice Runtime]

    V --> M{Execution Mode}
    M -->|Cascaded| STT[STT Adapter]
    STT --> ORCH[Conversation Orchestrator]
    ORCH --> TTS[TTS Adapter]
    M -->|Native V2V| V2V[Speech-to-Speech Adapter]
    M -->|Hybrid| FG[Foreground Voice Agent]
    FG <--> ORCH

    ORCH <--> BUS[Event Bus]
    BUS <--> BG[Background Agent Runtime]
    BG <--> LLM[LLM / LangGraph / Custom Agent]
    BG <--> TOOLS[Tools / MCP / APIs / RAG]

    ORCH <--> APP[Application Action Router]
    APP <--> C

    S <--> DB[(PostgreSQL)]
    BUS <--> REDIS[(Redis / NATS)]
    G --> OBS[Tracing / Metrics / Logs]
    V --> OBS
    BG --> OBS
```

## 3.2 Logical services

  -----------------------------------------------------------------------
  Service                 Responsibility          Initial implementation
  ----------------------- ----------------------- -----------------------
  API Gateway             Authentication, tenant  FastAPI
                          routing, REST API       

  Realtime Gateway        WebSocket/WebRTC        LiveKit integration +
                          session ingress         WebSocket

  Session Manager         Session lifecycle,      FastAPI + PostgreSQL +
                          state, participant      Redis
                          metadata                

  Voice Runtime           Audio pipeline and turn Python, Pipecat or
                          management              custom pipeline

  Provider Registry       STT/TTS/V2V provider    Python adapter registry
                          configuration           

  Conversation            Foreground dialogue and Python async services
  Orchestrator            routing                 

  Background Agent        Delegated tasks and     LangGraph + workers
  Runtime                 long-running agent work 

  Event Bus               Reliable task and       NATS or Redis Streams
                          application events      

  Action Router           Typed agent-to-app      FastAPI/WebSocket
                          actions                 

  Tool Gateway            Tool registry,          MCP + internal tools
                          authorization,          
                          execution               

  Evaluation Service      Simulation, scoring,    Python workers
                          post-session evaluation 

  Observability           Logs, traces, metrics,  OpenTelemetry stack
                          recordings metadata     

  Admin Console           Projects, agents,       React / Next.js
                          providers, sessions,    
                          analytics               
  -----------------------------------------------------------------------

The initial deployment may use a modular monolith with separate worker
processes. Service boundaries should be reflected in code interfaces so
high-load components can later be extracted.

------------------------------------------------------------------------

# 4. Core Execution Modes

## 4.1 Mode A: Cascaded STT → LLM → TTS

### Flow

1.  Client captures microphone audio.
2.  Audio frames are streamed to the realtime gateway.
3.  Voice activity detection identifies speech boundaries.
4.  STT provider emits partial and final transcripts.
5.  Turn manager determines when the user turn is complete.
6.  Conversation orchestrator sends the user turn and session context to
    the foreground agent.
7.  Agent may respond directly or delegate a task.
8.  Response text is streamed to the TTS provider.
9.  Generated audio chunks are streamed to the client.
10. Transcript, timing, provider metadata, and events are recorded.

### Requirements

-   Partial transcription events.
-   Final transcription events.
-   Configurable endpointing and silence thresholds.
-   Streaming TTS where available.
-   Text/audio chunk alignment where supported.
-   Barge-in: stop or cancel current speech when the user starts
    speaking.
-   Provider timeout and fallback handling.
-   Language and pronunciation configuration.
-   Optional transcript redaction.

### Adapter contract

``` python
class STTProvider:
    async def start_stream(self, config, callbacks): ...
    async def send_audio(self, session_id: str, audio: bytes): ...
    async def finish_turn(self, session_id: str): ...
    async def close(self, session_id: str): ...

class TTSProvider:
    async def synthesize_stream(self, text_stream, config): ...
    async def cancel(self, response_id: str): ...
```

Implementations must normalize provider output into internal events. Do
not expose provider-specific payloads directly to application clients.

## 4.2 Mode B: Native speech-to-speech

### Flow

1.  Client streams audio to a compatible realtime speech model.
2.  Provider performs audio perception, dialogue generation, and audio
    generation.
3.  Provider events are normalized into internal session events.
4.  Tool calls are intercepted and authorized by the platform.
5.  Generated audio and supported transcript events are relayed to the
    client.
6.  The platform records usage, timing, and evaluation evidence.

### Requirements

-   Provider session creation and expiration.
-   Secure credential handling; never expose permanent provider secrets
    to browsers.
-   Ephemeral client credentials when supported.
-   Audio input/output format negotiation.
-   Tool-call normalization.
-   Interrupt and cancellation support where available.
-   Capability discovery for transcripts, input transcription, output
    transcription, function calling, and turn detection.
-   Graceful fallback to cascaded mode when configured and technically
    possible.

### Important limitation

Native speech-to-speech providers do not all expose identical
transcripts, timing, tool-call, or interruption semantics. The platform
must publish provider capabilities rather than pretending every provider
supports every feature.

## 4.3 Mode C: Hybrid foreground + background agents

This is a core differentiator.

### Responsibilities

**Foreground voice agent** - Maintains immediate conversational
responsiveness. - Acknowledges requests. - Handles clarification and
simple questions. - Manages turn-taking and interruption. - Delegates
long-running tasks. - Receives background results. - Explains results
naturally to the user.

**Background agent** - Performs complex reasoning. - Executes RAG
retrieval. - Calls business APIs and tools. - Runs multi-step
workflows. - Maintains task progress. - Produces structured results and
evidence. - Never directly controls audio output unless explicitly
configured.

### Example

User: "Compare our last three quarterly reports and tell me why revenue
declined."

1.  Foreground agent acknowledges the request.
2.  Background agent receives a task with a stable task ID.
3.  Background agent retrieves reports and analyzes them.
4.  Foreground agent remains available for additional questions.
5.  User asks: "Focus on enterprise revenue."
6.  Foreground agent sends a scoped follow-up or updates the existing
    task.
7.  Background agent returns a structured result.
8.  Foreground agent summarizes the findings in speech.
9.  Application displays a chart and source references.

### Delegation contract

``` json
{
  "task_id": "task_01J...",
  "session_id": "session_01J...",
  "conversation_id": "conv_01J...",
  "parent_turn_id": "turn_01J...",
  "type": "agent.delegate",
  "input": {
    "query": "Compare the last three quarterly reports",
    "constraints": ["Focus on enterprise revenue"]
  },
  "priority": "normal",
  "deadline_ms": 60000,
  "cancellation_policy": "cooperative"
}
```

### Background task lifecycle

``` mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    queued --> cancelled
    running --> waiting_for_tool
    waiting_for_tool --> running
    running --> completed
    running --> failed
    running --> cancellation_requested
    cancellation_requested --> cancelled
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

Every task must support: - Status query. - Progress events. -
Cancellation request. - Deadline and timeout. - Retry policy. -
Idempotency key. - Result payload. - Error payload. - Parent-child task
relationships.

A result from an obsolete or superseded task must not be spoken as if it
answers the latest user request. Use task versions or explicit
supersession metadata.

------------------------------------------------------------------------

# 5. Bidirectional Application Communication

## 5.1 Agent-to-application actions

The agent can emit typed actions such as:

-   `ui.show_card`
-   `ui.update_component`
-   `ui.navigate`
-   `ui.highlight`
-   `ui.open_modal`
-   `ui.populate_form`
-   `ui.request_confirmation`
-   `workflow.start`
-   `workflow.cancel`
-   `notification.show`

Actions must be validated against a project-level action schema and
permission policy.

Example:

``` json
{
  "event_id": "evt_01J...",
  "type": "agent.action",
  "session_id": "session_01J...",
  "turn_id": "turn_01J...",
  "action": {
    "name": "ui.show_card",
    "payload": {
      "title": "Recommended laptop",
      "product_id": "prod_123",
      "price": 1299
    }
  },
  "requires_confirmation": false
}
```

## 5.2 Application-to-agent events

The client can send: - `app.page_changed` - `app.user_selection` -
`app.form_updated` - `app.action_completed` - `app.action_failed` -
`app.context_updated` - `app.user_confirmed` - `app.user_rejected`

Example:

``` json
{
  "event_id": "evt_01K...",
  "type": "app.user_selection",
  "session_id": "session_01J...",
  "payload": {
    "entity_type": "product",
    "entity_id": "prod_123",
    "selected": true
  }
}
```

## 5.3 Action security

-   Only registered action names may be executed.
-   Validate payloads against JSON Schema.
-   Enforce project and user permissions.
-   Require explicit confirmation for consequential actions.
-   Do not allow an LLM to execute arbitrary JavaScript.
-   Separate presentation actions from external side-effect actions.
-   Record action request, validation, execution, and outcome.
-   Use idempotency keys for actions that may be retried.

------------------------------------------------------------------------

# 6. Conversation and Session State

## 6.1 Core entities

  Entity           Description
  ---------------- ------------------------------------------------
  Organization     Tenant/customer account
  Project          Application or environment
  Agent            Configured conversational agent
  Session          Live interaction instance
  Participant      User, agent, listener, or system participant
  Conversation     Persistent logical conversation
  Turn             One user or agent conversational turn
  Event            Immutable normalized event
  Task             Background delegated work
  Tool execution   Invocation and result of a tool
  Recording        Audio recording metadata and storage reference
  Evaluation       Session or turn quality assessment

## 6.2 State ownership

-   PostgreSQL is the durable source of truth for projects,
    configurations, sessions, tasks, and metadata.
-   Redis is used for ephemeral session state, locks, rate limits, and
    short-lived coordination.
-   Event bus is used for asynchronous event delivery.
-   Object storage is used for audio recordings and large artifacts.
-   Vector database is optional and belongs to the customer's RAG layer
    or a platform-managed retrieval service.

Do not rely on Redis as the only source of truth for completed tasks or
billing records.

## 6.3 Session state machine

``` mermaid
stateDiagram-v2
    [*] --> created
    created --> connecting
    connecting --> active
    connecting --> failed
    active --> reconnecting
    reconnecting --> active
    active --> ending
    active --> failed
    ending --> completed
    failed --> [*]
    completed --> [*]
```

A session must have: - Unique ID. - Organization and project IDs. -
Agent configuration version. - Channel and transport. - Selected
execution mode. - Provider configuration references. - Participant
identities and roles. - Creation, activation, and end timestamps. -
Current turn and task references. - Consent and recording status.

------------------------------------------------------------------------

# 7. Event Architecture

## 7.1 Normalized event envelope

All internal and client-facing events must follow a common envelope:

``` json
{
  "event_id": "evt_01J...",
  "event_type": "transcript.partial",
  "schema_version": "1.0",
  "organization_id": "org_123",
  "project_id": "proj_123",
  "session_id": "session_123",
  "conversation_id": "conv_123",
  "turn_id": "turn_123",
  "task_id": null,
  "sequence": 42,
  "timestamp": "2026-12-08T00:00:00Z",
  "source": "stt.deepgram",
  "payload": {}
}
```

## 7.2 Event categories

**Transport** - `session.created` - `session.connected` -
`session.reconnected` - `session.ended` - `transport.error`

**Audio** - `audio.input.started` - `audio.input.chunk` -
`audio.input.ended` - `audio.output.started` - `audio.output.chunk` -
`audio.output.ended` - `audio.output.cancelled`

**Speech** - `speech.started` - `speech.stopped` -
`transcript.partial` - `transcript.final` - `speaker.detected`

**Conversation** - `turn.started` - `turn.completed` -
`agent.response.started` - `agent.response.delta` -
`agent.response.completed` - `agent.interrupted`

**Agent and task** - `agent.delegate` - `task.queued` - `task.started` -
`task.progress` - `task.completed` - `task.failed` - `task.cancelled`

**Tools** - `tool.requested` - `tool.approved` - `tool.started` -
`tool.completed` - `tool.failed`

**Application** - `agent.action` - `app.event` -
`app.action.completed` - `app.action.failed`

## 7.3 Event delivery guarantees

-   Events have unique IDs and monotonic sequence numbers within a
    session stream.
-   Consumers must tolerate duplicate delivery.
-   Durable task and action events must be persisted.
-   Audio frames are ephemeral and should not be placed on a durable
    general-purpose event bus.
-   Support replay of persisted events for debugging and evaluation.
-   Define ordering guarantees per session, not globally.
-   Use acknowledgements for reliable task events.

------------------------------------------------------------------------

# 8. Audio and Realtime Requirements

## 8.1 Audio formats

The platform must support negotiated formats rather than assume one
universal codec.

Initial targets: - PCM16. - 16 kHz and 24 kHz where
provider-compatible. - Opus for WebRTC transport. - Mono voice input by
default. - Provider-specific output formats through adapters.

Every stream must declare: - Sample rate. - Channel count. - Encoding. -
Frame duration. - Timestamp or sequence number.

## 8.2 Realtime features

-   Voice activity detection.
-   Endpointing.
-   Partial transcription.
-   Barge-in and interruption.
-   Audio chunk streaming.
-   Playback cancellation.
-   Echo cancellation where available in the client.
-   Noise suppression where available.
-   Reconnection and session recovery.
-   Configurable silence timeout.
-   Configurable maximum turn duration.
-   Language selection and detection where supported.

## 8.3 Interruption behavior

When user speech begins while the agent is speaking:

1.  Detect speech start.
2.  Stop or fade current playback.
3.  Cancel TTS generation or provider response if supported.
4.  Mark the assistant response as interrupted.
5.  Preserve already-spoken content in conversation history with an
    interrupted status.
6.  Process the new user turn.
7.  Prevent late audio chunks from the cancelled response from playing.

Use response IDs and generation IDs to reject stale chunks.

## 8.4 Latency targets

Targets are engineering goals, not provider guarantees.

  -----------------------------------------------------------------------
  Metric                                                   Initial target
  ------------------------------ ----------------------------------------
  Gateway event overhead                                         \< 50 ms

  Partial transcript delivery             \< 500 ms after speech segment,
                                                       provider-dependent

  Cascaded time to first audio         \< 1.5 s for simple requests under
                                                     favorable conditions

  Native V2V first audio         Measure by provider; optimize for \< 1 s
                                                           where feasible

  Barge-in stop latency                                  \< 250 ms target

  Internal event dispatch                                       \< 100 ms

  Background task                                               \< 300 ms
  acknowledgement                
  -----------------------------------------------------------------------

Measure P50, P95, and P99 under realistic concurrency. Do not optimize
only average latency.

------------------------------------------------------------------------

# 9. Provider Adapter Architecture

> **Version 2.0 rule:** Provider adapters are adapters to locally hosted inference services by default. References below to hosted vendor APIs are legacy extension points only and must not be used by the default implementation. See Section 22 for the mandatory local model stack and deployment rules.

## 9.1 Provider categories

**STT** - Deepgram. - OpenAI transcription. - Whisper self-hosted. -
AssemblyAI. - Other compatible streaming STT providers.

**TTS** - ElevenLabs. - Cartesia. - OpenAI TTS. - Azure Speech. - Other
streaming TTS providers.

**Native speech-to-speech** - OpenAI Realtime. - Gemini Live. - Other
compatible realtime audio models.

**LLM and agent** - OpenAI. - Anthropic Claude. - Google Gemini. -
vLLM-hosted models. - LangGraph. - Custom HTTP/WebSocket agent
endpoints.

These are integration candidates, not a claim that every provider is
already implemented.

## 9.2 Capability model

Each provider adapter must declare capabilities:

``` json
{
  "provider": "example",
  "type": "speech_to_speech",
  "capabilities": {
    "streaming_input": true,
    "streaming_output": true,
    "input_transcription": true,
    "output_transcription": true,
    "tool_calling": true,
    "barge_in": true,
    "voice_selection": true,
    "speaker_labels": false,
    "language_detection": false
  }
}
```

The runtime must validate requested features against provider
capabilities and return actionable configuration errors.

## 9.3 Provider registry

Requirements: - Register and configure providers per
organization/project. - Store secrets encrypted. - Support global
defaults and project overrides. - Support model, voice, language, and
sampling settings. - Validate credentials. - Run provider health
checks. - Track provider latency, errors, and usage. - Support fallback
policies. - Never expose provider secrets in client SDK responses or
logs.

------------------------------------------------------------------------

# 10. Agent Runtime and Tooling

## 10.1 Agent integration options

Support: 1. Built-in simple agent. 2. HTTP agent endpoint. 3. WebSocket
streaming agent endpoint. 4. LangGraph integration. 5. MCP tool
integration. 6. Custom Python callback/worker.

## 10.2 Agent contract

Input: - Session and conversation identifiers. - User turn. - Recent
conversation context. - Relevant application context. - User and tenant
metadata permitted by policy. - Available tool definitions. - Current
task state.

Output: - Streaming text deltas where supported. - Tool requests. -
Delegation requests. - Typed UI actions. - Completion or error status. -
Structured metadata and citations.

## 10.3 Tool gateway

The platform must provide a central tool gateway for: - Tool
registration. - JSON Schema validation. - Authentication and
authorization. - Timeouts. - Retry policies. - Idempotency. - Human
approval. - Audit logs. - Result size limits. - Sensitive-data
filtering.

Never give the model unrestricted access to internal networks, shell
commands, databases, or arbitrary URLs.

## 10.4 MCP

MCP support should include: - Configurable MCP servers. - Authentication
and secret references. - Tool discovery. - Tool schema normalization. -
Per-project tool allowlists. - Tool execution timeouts. - Audit logs. -
Permission checks. - Server health checks.

------------------------------------------------------------------------

# 11. Listener Mode

Add an optional passive listening mode for meetings, calls, interviews,
and coaching.

Capabilities: - Receive audio without generating conversational
responses. - Streaming transcription. - Speaker diarization where
supported. - Speaker labels and role metadata. - Topic and intent
extraction. - Summaries and action items. - Live coaching suggestions. -
Structured event output to frontend applications.

Listener mode must clearly indicate recording/listening state and
enforce consent, retention, and applicable privacy requirements.

Do not claim speaker identity from voice alone. Speaker labels should be
treated as session-level labels unless identity is independently
authenticated.

------------------------------------------------------------------------

# 12. SDK and Developer Experience

## 12.1 JavaScript/TypeScript SDK

Proposed package: `@yourbrand/voice-sdk`

Example:

``` typescript
import { VoiceClient } from "@yourbrand/voice-sdk";

const voice = new VoiceClient({
  token: ephemeralToken,
  transport: "webrtc"
});

voice.on("transcript.partial", event => {
  console.log(event.text);
});

voice.on("agent.action", async event => {
  // Validate and dispatch a registered application action.
  await actionRegistry.execute(event.action);
});

voice.on("task.progress", event => {
  updateTaskUI(event);
});

await voice.connect({
  projectId: "project_123",
  agentId: "agent_123",
  mode: "hybrid"
});

await voice.startMicrophone();
```

## 12.2 React hooks

Proposed hooks:

``` typescript
const {
  connect,
  disconnect,
  status,
  isListening,
  isSpeaking,
  transcript,
  error
} = useVoiceSession(config);

const {
  actions,
  registerAction,
  executeAction
} = useAgentActions();

const {
  tasks,
  cancelTask,
  getTask
} = useBackgroundTasks();
```

Hooks must manage lifecycle cleanup, reconnect behavior, and event
subscription cleanup.

## 12.3 Python SDK

Proposed package: `voicebridge`

``` python
from voicebridge import VoiceAgent, VoiceSession

agent = VoiceAgent(
    mode="hybrid",
    foreground_provider="realtime_provider",
    background_agent="langgraph_agent",
)

@agent.on("user.turn.completed")
async def handle_turn(event, session: VoiceSession):
    if event.requires_research:
        task = await session.delegate(
            agent="enterprise_research",
            input={"query": event.text},
        )
        await session.say("I'll investigate that now.")
        return

    await session.respond(event.text)

await agent.run()
```

The SDK should be thin. Business logic and orchestration should remain
in the server-side runtime.

## 12.4 Developer console

Build a web console with: - Organizations and projects. - API keys and
ephemeral token configuration. - Agent configuration. - Provider
configuration. - Voice and language selection. - Tool and MCP
registry. - Session explorer. - Live transcript viewer. - Audio playback
where consent and retention permit. - Event timeline. - Background task
explorer. - Evaluation dashboard. - Usage and cost analytics. - Webhook
configuration. - Environment management.

------------------------------------------------------------------------

# 13. API Specification

Use versioned REST APIs and streaming WebSocket/WebRTC transports.

## 13.1 REST endpoints

  Method   Endpoint                     Purpose
  -------- ---------------------------- -------------------------------
  POST     `/v1/sessions`               Create session
  GET      `/v1/sessions/{id}`          Get session
  POST     `/v1/sessions/{id}/token`    Create ephemeral client token
  POST     `/v1/sessions/{id}/end`      End session
  GET      `/v1/sessions/{id}/events`   Retrieve event history
  GET      `/v1/sessions/{id}/tasks`    List background tasks
  GET      `/v1/tasks/{id}`             Get task status
  POST     `/v1/tasks/{id}/cancel`      Cancel task
  POST     `/v1/agents`                 Create agent
  GET      `/v1/agents/{id}`            Get agent
  PATCH    `/v1/agents/{id}`            Update agent
  POST     `/v1/providers`              Register provider
  GET      `/v1/providers`              List providers
  POST     `/v1/tools`                  Register tool
  POST     `/v1/evaluations`            Start evaluation
  GET      `/v1/evaluations/{id}`       Get evaluation

## 13.2 Session creation example

``` json
{
  "project_id": "project_123",
  "agent_id": "agent_123",
  "channel": "web",
  "mode": "hybrid",
  "voice": {
    "provider": "configured_default",
    "language": "en"
  },
  "context": {
    "page": "/dashboard",
    "user_role": "analyst"
  },
  "recording": {
    "enabled": false
  }
}
```

Response:

``` json
{
  "session_id": "session_123",
  "status": "created",
  "transport": {
    "type": "webrtc",
    "connection_url": "server-generated-url"
  },
  "client_token": "short-lived-token",
  "expires_at": "2026-12-08T01:00:00Z"
}
```

The example URL and token are placeholders. Production responses must
use generated, short-lived credentials.

## 13.3 WebSocket protocol

Example event:

``` json
{
  "type": "transcript.final",
  "event_id": "evt_123",
  "session_id": "session_123",
  "sequence": 17,
  "payload": {
    "text": "Find the latest quarterly report",
    "language": "en",
    "is_final": true
  }
}
```

Define explicit schemas for: - Client authentication. - Session join. -
Audio start/stop. - Application event. - Agent action. - Transcript. -
Task updates. - Error and reconnect messages.

------------------------------------------------------------------------

# 14. Data Model

Suggested initial PostgreSQL tables:

``` text
organizations
users
organization_members
projects
api_keys
agents
agent_versions
provider_configs
tool_definitions
mcp_servers
sessions
session_participants
conversations
turns
events
background_tasks
tool_executions
recordings
evaluations
evaluation_results
usage_records
webhooks
audit_logs
```

Important requirements: - Every tenant-owned table includes
`organization_id`. - Enforce tenant isolation at query and authorization
layers. - Use immutable IDs such as UUIDv7 or ULID. - Store timestamps
in UTC. - Store configuration versions to reproduce old sessions. - Use
JSONB only for genuinely flexible metadata, not every relational
field. - Keep large audio and artifacts outside PostgreSQL. - Add
retention and deletion workflows.

------------------------------------------------------------------------

# 15. Security, Privacy, and Compliance

## 15.1 Authentication

-   Organization-scoped API keys.
-   Short-lived client session tokens.
-   Server-to-server authentication.
-   Optional OAuth/OIDC and SSO.
-   Role-based access control.
-   Per-project permissions.

## 15.2 Security controls

-   TLS in transit.
-   Encryption at rest.
-   Encrypted provider secrets.
-   Secret rotation.
-   Tenant isolation.
-   Rate limiting and quotas.
-   Input validation and output filtering.
-   Tool authorization.
-   Audit logging.
-   Signed webhooks.
-   Replay protection.
-   Abuse detection.
-   Secure recording access.

## 15.3 Privacy controls

-   Recording disabled by default unless explicitly configured.
-   Consent state recorded per session where applicable.
-   Configurable audio/transcript retention.
-   User deletion and export workflows.
-   PII redaction options.
-   Regional storage configuration where supported.
-   No use of customer recordings for model training without explicit
    authorization.
-   Document subprocessors and data flows.

Do not claim HIPAA, GDPR, SOC 2, or other compliance certification
merely because controls have been implemented. Certification and legal
applicability require separate validation.

------------------------------------------------------------------------

# 16. Reliability and Scaling

## 16.1 Concurrency

The architecture must support: - Many simultaneous voice sessions. -
Independent background tasks. - Per-tenant concurrency limits. -
Backpressure. - Queue limits. - Graceful degradation. - Worker
autoscaling. - Session affinity where required by the media transport.

## 16.2 Failure handling

  -----------------------------------------------------------------------
  Failure                             Expected behavior
  ----------------------------------- -----------------------------------
  STT provider outage                 Retry or switch configured provider

  TTS provider outage                 Fallback provider or text response

  Native V2V outage                   Switch to cascaded mode if possible

  Background agent timeout            Notify foreground and allow retry

  Event bus unavailable               Buffer or reject safely; do not
                                      silently lose durable tasks

  Client disconnect                   Preserve session state for
                                      configured recovery window

  Duplicate task event                Deduplicate by event/task ID

  Late agent result                   Reject or mark stale if task
                                      superseded

  Tool failure                        Return structured error to agent

  Worker crash                        Recover task according to retry
                                      policy
  -----------------------------------------------------------------------

## 16.3 Scaling strategy

Start with: - Stateless FastAPI API instances. - Realtime media handled
by LiveKit or dedicated gateway instances. - Separate voice workers. -
Separate background agent workers. - Redis for ephemeral coordination. -
NATS or Redis Streams for durable asynchronous work, with explicit
delivery guarantees. - PostgreSQL for durable metadata. - S3-compatible
object storage for recordings and artifacts.

Scale the realtime media plane independently from the agent compute
plane.

------------------------------------------------------------------------

# 17. Observability, Evaluation, and Analytics

## 17.1 Distributed tracing

Use OpenTelemetry trace propagation across: - Client session. - Realtime
gateway. - Voice pipeline. - STT/TTS provider calls. - Foreground
agent. - Background task. - LLM calls. - Tool executions. - Application
actions.

Every turn should be traceable through a shared trace ID and correlation
IDs.

## 17.2 Metrics

**Realtime** - Active sessions. - Connection success rate. - Audio
packet/frame loss where measurable. - Reconnection count. - Input/output
audio duration.

**Speech** - STT latency. - Word error rate on labeled evaluation
sets. - TTS time to first audio. - Audio generation duration. - Language
detection accuracy.

**Agent** - Time to first response. - Tool-call success rate. -
Background task completion rate. - Task timeout rate. - Delegation
accuracy. - Token and model cost.

**Conversation** - Interruption count. - Barge-in recovery time. - User
turn completion. - Task completion rate. - Human handoff rate. - User
satisfaction where collected.

## 17.3 Evaluation framework

Build three evaluation layers:

1.  **Simulation evaluation:** synthetic conversations and scripted test
    scenarios.
2.  **Turn-level evaluation:** correctness, latency, tool use, safety,
    and response quality.
3.  **Post-session evaluation:** task completion, conversation quality,
    policy compliance, and user outcome.

Evaluation dimensions:

  Dimension            Example metric
  -------------------- -----------------------------
  Speech recognition   WER
  Response latency     P50/P95 TTFA
  Task completion      Completion rate
  Tool use             Correct tool-call rate
  Agent quality        Rubric-based LLM evaluation
  Context retention    Context accuracy
  Interruption         Recovery success
  Safety               Policy violation rate
  Cost                 Cost per successful task

Use human-labeled reference datasets for objective metrics. LLM-as-judge
scores must be calibrated against human review.

------------------------------------------------------------------------

# 18. Suggested Repository Structure

``` text
voice-platform/
├── apps/
│   ├── api/
│   ├── realtime-gateway/
│   ├── admin-console/
│   ├── docs/
│   └── demo-app/
├── packages/
│   ├── js-sdk/
│   ├── react-sdk/
│   ├── python-sdk/
│   ├── event-schemas/
│   └── client-types/
├── services/
│   ├── session-manager/
│   ├── voice-runtime/
│   ├── conversation-orchestrator/
│   ├── background-agent-runtime/
│   ├── tool-gateway/
│   ├── provider-registry/
│   ├── evaluation-service/
│   └── webhook-service/
├── adapters/
│   ├── stt/
│   ├── tts/
│   ├── speech-to-speech/
│   ├── llm/
│   ├── agent/
│   ├── mcp/
│   └── transport/
├── infrastructure/
│   ├── docker/
│   ├── kubernetes/
│   ├── terraform/
│   └── monitoring/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── realtime/
│   ├── load/
│   ├── security/
│   └── evaluations/
├── examples/
│   ├── cascaded-agent/
│   ├── native-v2v/
│   ├── hybrid-agent/
│   ├── react-dashboard/
│   └── phone-agent/
└── README.md
```

------------------------------------------------------------------------

# 19. Implementation Roadmap

## Phase 0 --- Architecture and technical validation

Deliver: - Architecture decision records. - Provider capability
matrix. - Audio transport proof of concept. - Latency benchmark for one
STT/TTS pair and one native V2V provider. - Session and event schema. -
Security threat model.

Exit criteria: - A browser can establish a voice session. - Audio can
stream in both directions. - Provider adapter boundaries are validated.

## Phase 1 --- MVP cascaded voice platform

Build: - FastAPI backend. - React client SDK. - WebRTC or WebSocket
audio transport. - One streaming STT provider. - One streaming TTS
provider. - One LLM provider. - Basic VAD and endpointing. - Transcript
events. - Barge-in. - Session persistence. - Basic developer console.

Exit criteria: - End-to-end voice conversation works. - Sessions can
reconnect. - Audio and transcript events are observable. - Provider
secrets remain server-side.

## Phase 2 --- Hybrid agent orchestration

Build: - Foreground conversational agent. - Background agent workers. -
LangGraph integration. - Task lifecycle and cancellation. - Progress
events. - Shared session context. - Task supersession and stale-result
handling. - Tool gateway. - RAG example.

Exit criteria: - Foreground agent can respond while background agent
runs. - Multiple tasks can run concurrently. - User can interrupt,
clarify, and cancel. - Late results cannot corrupt current conversation
state.

## Phase 3 --- Native V2V

Build: - Realtime speech model adapter. - Ephemeral credential flow. -
Provider capability discovery. - Tool-call interception. - Transcript
normalization. - Cascaded fallback where possible. - Provider comparison
benchmarks.

Exit criteria: - Native speech-to-speech session works. -
Provider-specific limitations are exposed. - Mode switching is tested.

## Phase 4 --- Bidirectional application SDK

Build: - Agent action protocol. - Application event protocol. - React
hooks. - Action registry. - UI event examples. - Confirmation and
permission workflow. - Frontend state synchronization.

Exit criteria: - Agent can update a demo dashboard. - User interaction
can update agent context. - Unauthorized actions are rejected. - Actions
are traceable.

## Phase 5 --- Production platform

Build: - Multi-tenancy. - RBAC. - Billing and usage metering. - Rate
limits and quotas. - Provider health and failover. - Evaluation
dashboard. - Recording and retention controls. - Webhooks. - Kubernetes
deployment. - Load, resilience, and security tests.

## Phase 6 --- Advanced capabilities

-   Telephony adapters.
-   Listener mode.
-   Speaker diarization.
-   Multilingual conversations.
-   Human handoff.
-   Voice cloning only with appropriate consent and safeguards.
-   Advanced analytics.
-   Workflow templates.
-   Marketplace for providers and integrations.

------------------------------------------------------------------------

# 20. Acceptance Criteria

The first production-capable release is acceptable when all of the
following are demonstrated:

### Voice

-   [ ] User can start and end a browser voice session.
-   [ ] Audio streams in both directions.
-   [ ] Partial and final transcripts are delivered.
-   [ ] Agent speech can be interrupted.
-   [ ] Cancelled audio cannot play after a newer turn begins.
-   [ ] Provider errors are visible and recoverable.

### Agent orchestration

-   [ ] Existing HTTP or LangGraph agent can be integrated.
-   [ ] Foreground agent remains responsive during background tasks.
-   [ ] Background tasks have IDs and observable states.
-   [ ] Tasks support cancellation and deadlines.
-   [ ] Stale results are not presented as current answers.
-   [ ] Tool calls are authorized and audited.

### Application integration

-   [ ] Agent can emit typed UI actions.
-   [ ] Client can send application events.
-   [ ] Action schemas are validated.
-   [ ] Consequential actions require confirmation.
-   [ ] React SDK cleans up event subscriptions.

### Platform

-   [ ] Tenant isolation is tested.
-   [ ] Provider secrets are protected.
-   [ ] Session and task history is persisted.
-   [ ] Traces connect voice, LLM, tools, and background tasks.
-   [ ] Load tests report P50/P95/P99 latency.
-   [ ] Retention and deletion controls work.

------------------------------------------------------------------------

# 21. Claude Code Implementation Instructions

Use this section as the implementation brief for Claude Code.

## 21.1 Role

Act as a principal software architect and senior engineer specializing
in: - Real-time audio systems. - WebRTC and streaming protocols. -
Distributed asynchronous systems. - LLM and multi-agent orchestration. -
Python/FastAPI. - React/TypeScript SDK design. - Production security and
observability.

Implement the platform described in this specification. Do not merely
produce mockups or a static demo.

## 21.2 Mandatory engineering rules

1.  Start by inspecting the existing repository and documenting its
    current state.
2.  Produce an architecture plan and implementation checklist before
    making broad changes.
3.  Use typed interfaces and explicit schemas.
4.  Keep provider integrations behind adapters.
5.  Keep audio transport separate from agent orchestration.
6.  Keep foreground voice processing separate from background task
    execution.
7.  Implement cancellation, idempotency, timeouts, and stale-result
    protection from the beginning.
8.  Do not hardcode API keys or secrets.
9.  Do not fabricate provider capabilities. Verify each provider's
    current documentation.
10. Build runnable integration tests, not only unit tests.
11. Add structured logs, traces, and metrics.
12. Provide Docker Compose for local development.
13. Keep the first implementation small enough to run locally.
14. Do not implement every roadmap feature before the MVP works.
15. Document every significant architectural trade-off.

## 21.3 Required working order

**Step 1 --- Repository and architecture** - Inspect files and
dependencies. - Identify existing components worth retaining. - Create
`docs/architecture.md`. - Create `docs/implementation-plan.md`. - Create
architecture decision records.

**Step 2 --- Contracts first** - Define session, turn, task, provider,
and event schemas. - Define WebSocket protocol. - Define STT, TTS, V2V,
agent, and transport interfaces. - Add schema validation and contract
tests.

**Step 3 --- Build the vertical slice** - Start one browser session. -
Stream audio. - Transcribe speech. - Generate an LLM response. -
Synthesize audio. - Play audio in the browser. - Display live
transcripts.

**Step 4 --- Add hybrid orchestration** - Add foreground agent. - Add
background task worker. - Add event bus. - Add task status and
cancellation. - Add a working LangGraph example. - Test interruptions
and concurrent tasks.

**Step 5 --- Add bidirectional UI** - Add React SDK. - Add agent action
registry. - Add application-to-agent events. - Build a demo dashboard
with real UI updates.

**Step 6 --- Add native V2V** - Implement one native realtime
provider. - Normalize its events. - Test tool calling and interruption
behavior. - Add capability-based fallback.

**Step 7 --- Harden and document** - Add authentication and tenant
isolation. - Add observability. - Add integration and load tests. - Add
setup, deployment, and API documentation.

## 21.4 Required deliverables

-   Working backend.
-   Working React demo application.
-   TypeScript SDK.
-   Python SDK or documented Python integration interface.
-   At least one cascaded voice provider integration.
-   At least one native V2V provider integration.
-   Hybrid foreground/background agent workflow.
-   Bidirectional UI action demo.
-   Docker Compose environment.
-   Database migrations.
-   Automated tests.
-   OpenAPI specification.
-   Architecture and deployment documentation.
-   Example environment file with placeholders only.

## 21.5 Definition of done

A feature is not complete merely because its code exists. It must: - Run
locally. - Have a documented configuration path. - Have automated
tests. - Handle expected errors. - Emit useful observability data. -
Enforce security and authorization. - Have a working end-to-end
demonstration where applicable.

If a provider API, credential, or external service is unavailable,
implement a clearly labeled mock adapter for local development and keep
the real adapter interface intact. Never present mock behavior as a real
provider integration.

------------------------------------------------------------------------

# 22. Recommended MVP Technology Decisions

  Area                 MVP choice              Reason
  -------------------- ----------------------- ------------------------------------
  Backend              Python + FastAPI        Strong async and AI ecosystem
  Voice pipeline       Pipecat                 Composable audio pipeline
  Realtime transport   LiveKit                 Mature WebRTC infrastructure
  Frontend             React + TypeScript      SDK and application integration
  Background agents    LangGraph               Stateful multi-step workflows
  Event bus            NATS or Redis Streams   Asynchronous task communication
  Database             PostgreSQL              Durable relational state
  Ephemeral state      Redis                   Session coordination
  Object storage       S3-compatible           Recordings and artifacts
  Observability        OpenTelemetry           Cross-service tracing
  LLM observability    Langfuse                Prompt, trace, and token analytics
  Local deployment     Docker Compose          Reproducible developer setup

These are recommended implementation choices, not mandatory
dependencies. Preserve adapter interfaces so components can be replaced.

------------------------------------------------------------------------

# 23. Final Product Definition

The product should be positioned as:

**A real-time voice and agent orchestration framework for building
conversational applications.**

Its core value is not STT, TTS, or a particular LLM. Its value is the
coordination of:

1.  Human audio interaction.
2.  Real-time conversational behavior.
3.  Background autonomous reasoning.
4.  Application-level bidirectional events.
5.  Provider-agnostic model and tool integration.
6.  Evaluation and production operations.

The platform succeeds when a developer can connect an existing agent,
add a voice interface, expose application actions, and run the complete
experience without rebuilding their agent logic or surrendering control
of their data and infrastructure.


------------------------------------------------------------------------

# 22. Mandatory Local-First and Open-Weight Architecture

## 22.1 Non-negotiable deployment requirement

The platform must be capable of running end-to-end without sending audio,
transcripts, prompts, embeddings, documents, tool results, or user data to
an external model-inference provider.

**The default system must not call external inference APIs.** In
particular, do not require OpenAI, Anthropic, Google Gemini, Deepgram,
ElevenLabs, Cartesia, AssemblyAI, or another hosted inference service.

All model inference must run through locally hosted processes or
containers controlled by the operator. Models may be downloaded during
the installation/build process, but production inference must not depend
on a third-party endpoint.

Requirements:

- Download model weights from their official repositories during setup.
- Pin model revisions and record checksums.
- Store weights in a configurable local model directory or private
  artifact store.
- Run inference through local HTTP, gRPC, Unix socket, or in-process
  interfaces.
- Bind inference endpoints to private interfaces; never expose them
  directly to the public internet.
- Support an offline deployment mode after weights and dependencies have
  been installed.
- Disable runtime model downloads, external telemetry, and automatic
  provider fallback.
- Do not silently fall back to a hosted API if a local model fails.
- If a local model is unavailable, return a controlled error or use a
  configured local fallback.
- Include an outbound-network policy and a test that verifies no
  inference traffic leaves the deployment.
- Keep the model adapter interface provider-agnostic, but ship local
  adapters as the only enabled adapters in the default configuration.

External APIs may be added later as an explicit opt-in extension, but
they must be disabled by default, clearly labeled, and unnecessary for
the product to function.

## 22.2 Correct two-agent architecture

The platform must implement two logically separate agents. They may use
different models, different inference workers, and different execution
budgets.

```mermaid
flowchart TB
    USER[User microphone / speaker] <-->|Audio| CLIENT[Web / Mobile SDK]
    CLIENT <-->|WebRTC / WebSocket| GATEWAY[Realtime Gateway]
    GATEWAY <--> VOICE[AGENT 1: Foreground Voice Agent]

    subgraph LOCAL_VOICE["Self-hosted Voice Inference"]
        VAD[VAD: Silero / WebRTC]
        STT[STT: Qwen3-ASR / Faster-Whisper]
        DIALOGUE[Small local dialogue LLM]
        TTS[TTS: Qwen3-TTS / MOSS-TTS / Kokoro]
        V2V[Optional native V2V model]
    end

    VOICE <--> VAD
    VOICE <--> STT
    VOICE <--> DIALOGUE
    VOICE <--> TTS
    VOICE -. optional mode .-> V2V

    VOICE <-->|Async task / result events| BUS[NATS / Redis Streams]
    BUS <--> REASON[AGENT 2: Background Reasoning Agent]

    subgraph LOCAL_REASONING["Self-hosted Reasoning Inference"]
        LLM[Reasoning LLM: Qwen / DeepSeek distilled / Mistral]
        EMB[Embedding model: BGE-M3 / Qwen3-Embedding]
        RERANK[Reranker: BGE Reranker]
        RAG[Local RAG: Qdrant / pgvector]
        TOOLS[Tool Gateway / MCP / Internal APIs]
    end

    REASON <--> LLM
    REASON <--> EMB
    REASON <--> RERANK
    REASON <--> RAG
    REASON <--> TOOLS

    VOICE <--> STATE[(Session State)]
    REASON <--> STATE
    TOOLS <--> AUDIT[(Audit / PostgreSQL)]
```

### Agent 1 — Foreground Voice Agent

The Voice Agent owns the live conversational channel. It must:

- Receive streaming audio and manage audio session state.
- Perform VAD and streaming speech recognition in cascaded mode.
- Maintain low-latency dialogue and produce short acknowledgements.
- Handle turn-taking, endpointing, interruptions, and barge-in.
- Decide whether a request can be answered immediately or requires
  delegation.
- Delegate complex work asynchronously to Agent 2.
- Continue interacting while Agent 2 is working.
- Receive progress and completion events.
- Convert Agent 2's structured result into a concise spoken response.
- Own TTS playback and cancellation.
- Never wait synchronously for a long-running reasoning task.
- Never allow the reasoning worker to directly take over the audio
  stream by default.

The Voice Agent may use a compact local instruction model for dialogue
and delegation decisions. It may also use deterministic code for
turn-taking, state transitions, and policy checks. Do not use a large
reasoning model for every conversational turn.

### Agent 2 — Background Reasoning Agent

The Reasoning Agent owns deep and potentially long-running work. It
must:

- Run a separate locally hosted reasoning LLM.
- Perform multi-step reasoning and planning.
- Query local RAG indexes and databases.
- Use local embedding and reranking models.
- Call authorized tools through the Tool Gateway.
- Execute workflows using LangGraph or a comparable local orchestration
  framework.
- Emit progress, intermediate status, and completion events.
- Return typed structured results, evidence, citations, and errors.
- Support cancellation, deadlines, retries, and idempotency.
- Never write directly to the user's audio output in the default mode.

### Agent-to-agent contract

Use an asynchronous task protocol. The Voice Agent submits a task and
immediately receives an acknowledgement containing a task ID. The
Reasoning Agent publishes progress and a final result to the event bus.

Required identifiers:

- `task_id`
- `session_id`
- `conversation_id`
- `parent_turn_id`
- `task_version`
- `correlation_id`
- `idempotency_key`

The task payload must contain only the context required for that task.
Do not give the background worker unrestricted access to the entire
session store.

Example task request:

```json
{
  "type": "reasoning.task.requested",
  "task_id": "task_01JABC",
  "session_id": "session_01JXYZ",
  "conversation_id": "conversation_01JXYZ",
  "parent_turn_id": "turn_0042",
  "task_version": 1,
  "correlation_id": "corr_01J",
  "idempotency_key": "session_01JXYZ-turn_0042-v1",
  "deadline_ms": 90000,
  "input": {
    "user_request": "Compare the last three quarterly reports and explain the revenue decline.",
    "context_snapshot": {
      "active_workspace": "finance",
      "selected_period": "last_three_quarters"
    },
    "allowed_tools": ["reports.search", "reports.read", "analytics.revenue"]
  }
}
```

Example result:

```json
{
  "type": "reasoning.task.completed",
  "task_id": "task_01JABC",
  "session_id": "session_01JXYZ",
  "parent_turn_id": "turn_0042",
  "task_version": 1,
  "status": "completed",
  "result": {
    "answer": "Revenue declined primarily because enterprise renewals fell.",
    "key_findings": [
      {
        "claim": "Enterprise renewals were the largest contributor.",
        "evidence": ["report_q1.pdf:p12", "report_q2.pdf:p8"]
      }
    ],
    "confidence": 0.87,
    "citations": [
      {
        "source_id": "report_q1",
        "locator": "page 12"
      }
    ],
    "suggested_follow_up": "Compare renewal rates by customer segment."
  }
}
```

The Voice Agent validates the result, checks that its task version is
still current, and then decides what to say. A stale or superseded result
must not be presented as the answer to a newer request.

## 22.3 Recommended local model catalogue

The model registry must support multiple models per capability. Model
names below are candidate defaults, not hard-coded dependencies. Claude
Code must verify the official model card, runtime compatibility,
language coverage, license for both code and weights, and commercial-use
terms before selecting a checkpoint.

### Speech-to-text (STT)

| Model / project | Intended role | Notes |
|---|---|---|
| Qwen3-ASR (0.6B / 1.7B variants) | Multilingual recognition | Preferred candidate to benchmark for multilingual workloads; verify streaming backend and language coverage for the selected release |
| Faster-Whisper with Whisper large-v3-turbo | General-purpose transcription | Strong baseline; streaming behavior is implemented through chunking and incremental decoding, not native token streaming |
| Moonshine | Low-latency / edge recognition | Evaluate for lightweight English-first and supported-language use cases |
| sherpa-onnx | Local streaming inference runtime | Runtime supporting several offline speech models; not itself one single ASR model |

Implementation choice:
- Start with Faster-Whisper for a straightforward first vertical slice.
- Add Qwen3-ASR as a second model adapter and benchmark it on target
  languages, noisy audio, accents, and streaming latency.
- Keep model-specific chunking, decoding, and timestamp logic inside
  adapters.
- Do not claim native streaming if the selected model is being run with
  chunked transcription.

### Voice activity detection (VAD)

| Component | Intended role |
|---|---|
| Silero VAD | Primary neural VAD candidate |
| WebRTC VAD | Lightweight CPU fallback |
| Custom endpointing state machine | Combines VAD, silence duration, partial transcript stability, and turn policy |

VAD must be independent from STT so it can be replaced without changing
the agent contract.

### Text-to-speech (TTS)

| Model / project | Intended role | Notes |
|---|---|---|
| Qwen3-TTS | Primary expressive multilingual TTS candidate | Evaluate streaming support, voice design/cloning permissions, latency, and hardware needs |
| MOSS-TTS-Realtime | Low-latency streaming TTS candidate | Benchmark first-chunk latency and stability under concurrent sessions |
| Kokoro-82M | Lightweight fallback / low-resource TTS | Small model; useful for fast local synthesis and baseline comparisons |
| Piper | Lightweight offline TTS option | Review current engine license and the individual voice/model dataset license before distribution |

Implementation choice:
- Benchmark Qwen3-TTS and MOSS-TTS-Realtime for the main streaming
  voice.
- Keep Kokoro as a lightweight fallback where its supported languages
  and voice quality are sufficient.
- Do not assume that a model supports incremental streaming simply
  because it can synthesize audio in chunks. Measure time-to-first-audio
  and chunk cadence.

### Native speech-to-speech (V2V)

| Model / project | Intended role | Notes |
|---|---|---|
| NVIDIA PersonaPlex | Full-duplex speech-to-speech research / implementation candidate | Validate hardware requirements, code and weights license, and supported deployment path |
| Kyutai Moshi | Native speech-to-speech research candidate | Evaluate conversational latency, language support, and production readiness |
| Qwen3-Omni | Unified multimodal audio/text model candidate | Validate turn-taking and streaming audio generation in the selected checkpoint/runtime |
| MiniCPM-o family | Multimodal audio-capable model candidate | Evaluate audio interaction semantics and runtime support |

Native V2V is an optional execution mode, not a dependency for the MVP.
The platform must preserve the two-agent architecture even when Agent 1
uses a native speech-to-speech model. The background Reasoning Agent
remains a separate service and model.

Do not assume that a V2V model can safely execute arbitrary tools or
long-running workflows. All tool calls must still pass through the
platform Tool Gateway.

### Foreground dialogue model

Use a compact local instruction model for immediate dialogue,
acknowledgements, clarification, delegation classification, and
summarization.

Candidate family:
- Qwen3 small/medium instruction checkpoints, selected by measured
  latency and hardware fit.
- Other locally hosted instruction models may be added through the
  same adapter.

The foreground model must have a strict response-time budget. The Voice
Agent's turn manager, interruption handling, task lifecycle, and
permission checks must remain deterministic application code rather
than relying on LLM output.

### Background reasoning model

Candidate families:
- Qwen3 instruction/reasoning checkpoints.
- DeepSeek-R1 distilled checkpoints based on Qwen or Llama families.
- Mistral instruction/reasoning checkpoints.
- Other locally hosted models that pass the model evaluation suite.

Select model size based on available VRAM, quantization, context length,
concurrency, and quality tests. Do not automatically select the largest
model. The platform must support separate profiles for:
- Low-latency / lower-cost reasoning.
- High-quality multi-step reasoning.
- Code and structured data analysis.
- Tool-use and function-calling workloads.

### Embedding and reranking

Candidate components:
- BGE-M3 for multilingual dense/sparse retrieval use cases.
- Qwen3-Embedding family for embedding generation.
- BGE Reranker family for cross-encoder reranking.

The embedding model and reranker must also run locally. Record model
revision, vector dimension, normalization policy, tokenizer, and
distance metric with each index. Changing embedding models requires a
new index version or a controlled re-embedding migration.

## 22.4 Local inference and serving stack

Use a pluggable inference layer. Do not couple the application to a
single model server.

| Workload | Preferred serving candidates | Selection guidance |
|---|---|---|
| LLM serving | vLLM, SGLang | GPU serving, continuous batching, concurrent requests, streaming tokens |
| Quantized / local LLM | llama.cpp | GGUF models, CPU/GPU hybrid inference, developer workstation deployment |
| Speech models | Transformers, faster-whisper, sherpa-onnx, model-native serving | Use the runtime officially supported by each model |
| Audio pipelines | Pipecat or custom asyncio pipeline | Keep transport, VAD, STT, dialogue, and TTS as separate components |
| Realtime transport | LiveKit self-hosted or WebSocket gateway | No dependency on a hosted LiveKit Cloud service |
| Agent orchestration | LangGraph | Self-hosted workers and persistence |
| Event bus | NATS or Redis Streams | Durable task events, progress, cancellation, and result delivery |

All serving adapters must expose health, readiness, model metadata,
loaded revision, supported features, and resource usage.

Example internal-only model endpoints:

```text
http://llm-voice:8001/v1
http://llm-reasoning:8002/v1
http://stt:8003
http://tts:8004
http://embeddings:8005
http://reranker:8006
```

These are Docker-network service names for illustration. They must not
be public endpoints.

## 22.5 Hardware-aware model profiles

The platform must not assume a particular GPU. At startup, collect:
- GPU model and available VRAM.
- CPU model and available cores.
- System RAM.
- CUDA / ROCm / Metal availability.
- Model weight size and quantization.
- Estimated KV-cache and audio-model memory requirements.

Provide profiles such as:

1. **Developer workstation:** one GPU, low concurrency, quantized
   reasoning model, local STT and TTS.
2. **Single-node production:** separate processes or GPUs for voice and
   reasoning, bounded concurrency, model batching.
3. **Multi-GPU production:** independent voice and reasoning pools,
   autoscaling workers, queue-based admission control.

The scheduler must prioritize active voice sessions over background
reasoning jobs when GPU resources are contended. Background tasks may
be queued, throttled, or moved to a lower-priority model profile.

Never promise a model will fit in VRAM based only on parameter count.
Measure peak memory with the actual precision, context length, batch
size, and runtime.

## 22.6 Model registry and configuration

Create a database-backed model registry with at least:

```json
{
  "model_id": "qwen3-asr-local",
  "capability": "speech_to_text",
  "model_family": "Qwen3-ASR",
  "model_revision": "pinned-revision",
  "weights_path": "/models/asr/qwen3-asr",
  "runtime": "transformers",
  "quantization": "none",
  "license_code": "verify",
  "license_weights": "verify",
  "commercial_use_reviewed": false,
  "languages_tested": ["en"],
  "streaming_mode": "adapter_chunked",
  "enabled": true
}
```

Required fields:
- Stable model ID and capability.
- Model family, exact checkpoint, and pinned revision.
- Local filesystem or private artifact-store path.
- Inference runtime and runtime version.
- Precision / quantization.
- License URL and license identifier for code and weights.
- Commercial-use review status.
- Supported languages and tested capabilities.
- Hardware profile and measured latency.
- Enabled / disabled state.
- Evaluation score and date of last evaluation.

Do not mark a model as commercially approved based solely on a
repository's code license. Review the model weights, tokenizer,
derivative/base-model terms, voice datasets, and any usage restrictions.

## 22.7 Local model evaluation and selection

Create an evaluation harness before choosing production defaults.

STT metrics:
- Word error rate (WER) and character error rate (CER).
- Real-time factor (RTF).
- Partial transcript stability.
- Time to first partial and final transcript.
- Accuracy by language, accent, noise level, and microphone quality.

TTS metrics:
- Time to first audio.
- Real-time factor and chunk cadence.
- Naturalness and intelligibility ratings.
- Pronunciation accuracy.
- Speaker consistency.
- Interruption cancellation latency.
- Language and voice coverage.

Voice agent metrics:
- End-of-turn detection latency.
- Barge-in detection and stop latency.
- Time to first spoken response.
- User-perceived conversational delay.
- False interruption and missed interruption rates.
- Correct delegation rate.

Reasoning agent metrics:
- Task completion rate.
- Tool selection and tool execution accuracy.
- Retrieval recall / precision.
- Citation correctness.
- Structured output validity.
- Latency and GPU cost per completed task.
- Robustness against prompt injection and malicious retrieved content.

Use a representative test corpus. Report P50, P95, and P99; do not
select a model based only on a single demo conversation.

## 22.8 No-external-inference network policy

Add a deployment configuration:

```yaml
deployment:
  mode: self_hosted
  external_model_apis: false
  runtime_model_downloads: false
  external_telemetry: false
  hosted_fallbacks: false

inference:
  voice_llm:
    endpoint: http://llm-voice:8001/v1
  reasoning_llm:
    endpoint: http://llm-reasoning:8002/v1
  stt:
    endpoint: http://stt:8003
  tts:
    endpoint: http://tts:8004
  embeddings:
    endpoint: http://embeddings:8005
  reranker:
    endpoint: http://reranker:8006
```

Add tests that:
- Fail configuration validation if a hosted inference provider is
  enabled while `external_model_apis` is false.
- Fail closed if a local endpoint is unavailable.
- Verify that inference requests use only internal service hosts.
- Verify that logs do not contain audio payloads, secrets, or full
  sensitive transcripts by default.
- Verify that model serving containers do not require internet access
  at runtime.
- Provide an optional egress-deny Docker / Kubernetes network policy.

The product may need external network access for customer-authorized
business integrations, websites, or data sources. Those are tool
integrations, not model inference. They must be separately allowlisted,
permissioned, audited, and disabled unless configured.

## 22.9 License and model governance

"Open source" and "open weights" are not interchangeable. A public
checkpoint may have restrictions that prevent commercial use,
redistribution, voice cloning, or certain deployments.

Before shipping a model:
1. Inspect the repository license.
2. Inspect the exact checkpoint / weights license.
3. Inspect the base model and derivative-model terms.
4. Inspect the voice dataset and speaker consent terms.
5. Record attribution and notice requirements.
6. Record commercial-use status.
7. Pin the reviewed revision.
8. Have legal review for any unclear or custom license.

Treat model license metadata as a release gate. Do not bundle a model
whose commercial terms have not been approved for the intended use.

## 22.10 Revised MVP model and runtime choices

The first working vertical slice should use:

- Realtime transport: self-hosted LiveKit or the platform's own
  WebSocket gateway.
- Audio pipeline: Pipecat or a small custom asyncio pipeline.
- VAD: Silero VAD with WebRTC VAD fallback.
- STT: Faster-Whisper first; Qwen3-ASR as the next benchmarked adapter.
- Foreground dialogue: a compact local Qwen-family instruction model
  served locally.
- TTS: Qwen3-TTS or MOSS-TTS-Realtime after streaming benchmark;
  Kokoro as a lightweight baseline/fallback.
- Background reasoning: a separately served Qwen3 or DeepSeek-R1
  distilled model selected by hardware and quality evaluation.
- Agent orchestration: LangGraph.
- Event bus: NATS or Redis Streams.
- Durable state: PostgreSQL.
- Ephemeral state: Redis.
- RAG: Qdrant or pgvector, with local BGE-M3 / Qwen3 embeddings and
  local reranking.
- Observability: self-hosted OpenTelemetry, Prometheus, and Grafana.
- Frontend: React / Next.js with the TypeScript SDK.
- Deployment: Docker Compose for development; Kubernetes or equivalent
  orchestration for production.

Build the cascaded pipeline and the two-agent delegation loop first.
Add native V2V only after the core voice experience, cancellation,
delegation, and result delivery are stable.

------------------------------------------------------------------------

# 23. Revised Claude Code Instructions — Local-Only Implementation

These instructions supersede any earlier wording that suggests using
hosted model APIs as the default.

## 23.1 Implementation constraints

1. Implement the system as a self-hosted platform.
2. Do not call external LLM, STT, TTS, embedding, reranking, or
   speech-to-speech APIs.
3. Do not add API keys for hosted inference providers to `.env`.
4. Use local inference endpoints and model paths.
5. Make all model integrations replaceable through typed adapters.
6. Keep the foreground Voice Agent and background Reasoning Agent as
   separate logical services with separate model configurations.
7. Implement asynchronous delegation over NATS or Redis Streams.
8. Make the Voice Agent continue to handle user interaction while the
   Reasoning Agent is processing.
9. Implement task cancellation, versioning, idempotency, deadlines,
   progress events, and stale-result protection.
10. Keep model serving separate from API and session orchestration
    processes.
11. Do not download models automatically when the application starts.
12. Provide an explicit model setup command that downloads pinned
    weights after the operator accepts the licenses.
13. Add a local-only mode test and an outbound-network verification
    test.
14. Do not claim a model is open source or commercially usable without
    checking the exact model card and weights license.

## 23.2 Required repository additions

```text
models/
  registry.yaml
  README.md
  evaluation/
    stt/
    tts/
    dialogue/
    reasoning/

services/
  realtime-gateway/
  session-manager/
  voice-agent/
  reasoning-agent/
  model-gateway/
  tool-gateway/
  event-worker/

packages/
  model-adapters/
    stt/
    tts/
    v2v/
    llm/
    embeddings/
    rerankers/
  agent-contracts/
  event-contracts/

infra/
  docker/
    compose.yaml
  network/
    egress-policy.yaml

scripts/
  setup_models.py
  verify_model_licenses.py
  benchmark_models.py
  verify_no_external_inference.py
```

## 23.3 Required implementation sequence

**Phase 1 — Local infrastructure**
- Create Docker Compose with PostgreSQL, Redis, NATS, and local model
  serving services.
- Add health checks and private Docker networking.
- Add model registry and setup scripts.
- Add a local-only configuration profile.

**Phase 2 — Voice vertical slice**
- Implement browser audio capture and realtime transport.
- Add VAD and local STT.
- Add foreground dialogue model adapter.
- Add local TTS and streamed playback.
- Implement endpointing, interruption, and cancellation.
- Record latency metrics.

**Phase 3 — Two-agent delegation**
- Implement Voice Agent task classifier / delegation policy.
- Implement Reasoning Agent as a separate worker/service.
- Add asynchronous task protocol and event bus.
- Add local reasoning LLM.
- Add structured result schema and voice-agent response synthesis.
- Test multiple concurrent tasks, follow-up questions, task updates,
  cancellation, and stale results.

**Phase 4 — Local RAG and tools**
- Add local embeddings and reranker.
- Add Qdrant or pgvector.
- Add document ingestion and retrieval.
- Add MCP client support for locally configured MCP servers.
- Add tool allowlists, permissions, audit records, and approval flows.

**Phase 5 — Native speech-to-speech**
- Add one local V2V candidate behind an adapter.
- Benchmark it against the cascaded baseline.
- Preserve the separate Reasoning Agent and tool gateway.
- Add capability checks and fallback to the cascaded local pipeline.

**Phase 6 — Production readiness**
- Add load tests, GPU admission control, queue backpressure, and
  per-tenant limits.
- Add security review, retention controls, and network egress tests.
- Add model evaluation dashboards and deployment documentation.

## 23.4 Definition of done for local-first MVP

The MVP is complete only when all of the following work without hosted
inference APIs:

- A user can speak in a browser and receive a spoken response.
- STT, foreground dialogue, and TTS run on local inference services.
- The Voice Agent can delegate a complex task to the separate
  Reasoning Agent.
- The user can continue speaking while the Reasoning Agent works.
- The Reasoning Agent can use local RAG and authorized local tools.
- The Voice Agent receives a structured result and speaks it.
- User interruption cancels or supersedes speech correctly.
- Background task cancellation and stale-result handling work.
- The system supports multiple concurrent sessions within configured
  hardware limits.
- The application starts and runs after model weights are installed
  with outbound inference network access disabled.
- Automated tests verify no external model inference calls occur.
- Model revisions and licenses are recorded in the model registry.

