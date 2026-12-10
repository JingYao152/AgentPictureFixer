import { describe, expect, it } from "vitest";
import type {
  AgentMessageResponse,
  PlanResponse,
  RevisionSummary,
} from "../../../../api/generated/types.gen";
import type { ToolRunEvent } from "../../../../features/agent-bar/useSSE";
import {
  extractTaskRevisionId,
  resolvePlanRevisionRange,
  resolveSingleRevisionRange,
  resolveTurnRevisionRange,
} from "../turnRevisionHelpers";

const revisions: RevisionSummary[] = [
  { id: "rev-0", revision_number: 0, parent_revision_id: null, created_at: "2026-01-01T00:00:00Z" },
  {
    id: "rev-1",
    revision_number: 1,
    parent_revision_id: "rev-0",
    created_at: "2026-01-01T00:01:00Z",
  },
  {
    id: "rev-2",
    revision_number: 2,
    parent_revision_id: "rev-1",
    created_at: "2026-01-01T00:02:00Z",
  },
  {
    id: "rev-3",
    revision_number: 3,
    parent_revision_id: "rev-2",
    created_at: "2026-01-01T00:03:00Z",
  },
  {
    id: "rev-4",
    revision_number: 4,
    parent_revision_id: "rev-3",
    created_at: "2026-01-01T00:04:00Z",
  },
  {
    id: "rev-5",
    revision_number: 5,
    parent_revision_id: "rev-4",
    created_at: "2026-01-01T00:05:00Z",
  },
];

function makeAssistantMessage(overrides: Partial<AgentMessageResponse> = {}): AgentMessageResponse {
  return {
    id: "msg-1",
    session_id: "sess-1",
    role: "assistant",
    content: "Done",
    created_at: "2026-01-01T00:05:00Z",
    ...overrides,
  };
}

function makePlan(overrides: Partial<PlanResponse> = {}): PlanResponse {
  return {
    id: "plan-1",
    session_id: "sess-1",
    user_prompt: "Edit photo",
    status: "completed",
    created_at: "2026-01-01T00:04:00Z",
    dag_steps: [],
    ...overrides,
  };
}

describe("turnRevisionHelpers", () => {
  it("resolves multi-step ReAct turn before/after range from first step parent", () => {
    const msg = makeAssistantMessage({
      meta: {
        resolved_mode: "react",
        react_trace: [
          { iteration: 1, tool: "adjust_color", status: "succeeded", revision_id: "rev-4" },
          { iteration: 2, tool: "rotate_layer", status: "succeeded", revision_id: "rev-5" },
        ],
      },
    });

    expect(resolveTurnRevisionRange(msg, null, revisions)).toEqual({
      beforeRevisionId: "rev-3",
      afterRevisionId: "rev-5",
      beforeRevisionNumber: 3,
      afterRevisionNumber: 5,
    });
  });

  it("resolves completed Plan turn from step revision_ids when present", () => {
    const plan = makePlan({
      status: "completed",
      dag_steps: [
        {
          step_id: "s1",
          tool_name: "remove_background",
          status: "succeeded",
          revision_id: "rev-4",
        } as PlanResponse["dag_steps"] extends Array<infer T> | undefined
          ? T & { revision_id: string }
          : never,
        {
          step_id: "s2",
          tool_name: "relight",
          status: "succeeded",
          revision_id: "rev-5",
        } as PlanResponse["dag_steps"] extends Array<infer T> | undefined
          ? T & { revision_id: string }
          : never,
      ],
    });

    expect(resolveTurnRevisionRange(makeAssistantMessage(), plan, revisions)).toEqual({
      beforeRevisionId: "rev-3",
      afterRevisionId: "rev-5",
      beforeRevisionNumber: 3,
      afterRevisionNumber: 5,
    });
  });

  it("resolves completed Plan turn from started_revision_id and completed_revision_id", () => {
    const plan = makePlan({
      status: "completed",
      started_revision_id: "rev-2",
      completed_revision_id: "rev-5",
    });

    expect(resolvePlanRevisionRange(plan, revisions)).toEqual({
      beforeRevisionId: "rev-2",
      afterRevisionId: "rev-5",
      beforeRevisionNumber: 2,
      afterRevisionNumber: 5,
    });
  });

  it("returns null for non-completed plans", () => {
    const plan = makePlan({
      status: "running",
      started_revision_id: "rev-2",
      completed_revision_id: "rev-5",
    });
    expect(resolveTurnRevisionRange(makeAssistantMessage(), plan, revisions)).toBeNull();
  });

  it("resolves single revision range from message revision_id or async task", () => {
    const msg = makeAssistantMessage({ revision_id: "rev-2" });
    expect(resolveTurnRevisionRange(msg, null, revisions)).toEqual({
      beforeRevisionId: "rev-1",
      afterRevisionId: "rev-2",
      beforeRevisionNumber: 1,
      afterRevisionNumber: 2,
    });

    const taskEvent: ToolRunEvent = {
      event_type: "step_completed",
      session_id: "sess-1",
      tool_run_id: "run-1",
      tool_name: "remove_background",
      progress: 100,
      status: "succeeded",
      data: { revision_id: "rev-3" },
    };
    expect(extractTaskRevisionId(taskEvent)).toBe("rev-3");
    expect(resolveSingleRevisionRange("rev-3", revisions)).toEqual({
      beforeRevisionId: "rev-2",
      afterRevisionId: "rev-3",
      beforeRevisionNumber: 2,
      afterRevisionNumber: 3,
    });
  });

  it("returns null when parent revision is missing or equals after revision", () => {
    expect(resolveSingleRevisionRange("rev-0", revisions)).toBeNull();
    expect(resolveSingleRevisionRange("unknown-rev", revisions)).toBeNull();

    const selfParentRevisions: RevisionSummary[] = [
      {
        id: "rev-loop",
        revision_number: 1,
        parent_revision_id: "rev-loop",
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
    expect(resolveSingleRevisionRange("rev-loop", selfParentRevisions)).toBeNull();
  });
});
