"""Redis-backed selection state bound to one session revision."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast
import uuid

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from collections.abc import Awaitable

    import redis.asyncio as aioredis

SELECTION_TTL_SECONDS = 24 * 60 * 60
MAX_SELECTION_HISTORY = 50
MASK_TOOLS = frozenset({"erase_selection", "replace_selection", "inpaint"})

SELECTION_COMMIT_LUA = """
local key = KEYS[1]
local mask_id = ARGV[1]
local simulated = (ARGV[2] == "1")
local max_hist = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])

local raw_hist = redis.call("HGET", key, "history")
local raw_sim = redis.call("HGET", key, "simulated_history")
local raw_idx = redis.call("HGET", key, "index")

local history = (raw_hist and raw_hist ~= "") and cjson.decode(raw_hist) or {}
local sim_history = (raw_sim and raw_sim ~= "") and cjson.decode(raw_sim) or {}
local idx = tonumber(raw_idx) or -1

local new_hist = {}
local new_sim = {}
local keep_end = math.min(idx + 1, #history)
for i = 1, keep_end do
    new_hist[#new_hist + 1] = history[i]
    new_sim[#new_sim + 1] = sim_history[i] == true
end
new_hist[#new_hist + 1] = mask_id
new_sim[#new_sim + 1] = simulated

if #new_hist > max_hist then
    local trimmed_hist = {}
    local trimmed_sim = {}
    local start_i = #new_hist - max_hist + 1
    for i = start_i, #new_hist do
        trimmed_hist[#trimmed_hist + 1] = new_hist[i]
        trimmed_sim[#trimmed_sim + 1] = new_sim[i]
    end
    new_hist = trimmed_hist
    new_sim = trimmed_sim
end

local new_idx = #new_hist - 1
local hist_json = (#new_hist == 0) and "[]" or cjson.encode(new_hist)
local sim_json = (#new_sim == 0) and "[]" or cjson.encode(new_sim)

redis.call(
    "HSET",
    key,
    "mask_asset_id",
    mask_id,
    "history",
    hist_json,
    "simulated_history",
    sim_json,
    "index",
    tostring(new_idx)
)
redis.call("EXPIRE", key, ttl)
return {mask_id, hist_json, sim_json, tostring(new_idx)}
"""

SELECTION_UNDO_LUA = """
local key = KEYS[1]
local ttl = tonumber(ARGV[1])

local raw_hist = redis.call("HGET", key, "history")
local raw_sim = redis.call("HGET", key, "simulated_history")
local raw_idx = redis.call("HGET", key, "index")
local raw_mask = redis.call("HGET", key, "mask_asset_id") or ""

local history = (raw_hist and raw_hist ~= "") and cjson.decode(raw_hist) or {}
local sim_history = (raw_sim and raw_sim ~= "") and cjson.decode(raw_sim) or {}
local idx = tonumber(raw_idx) or -1

local hist_json = (#history == 0) and "[]" or cjson.encode(history)
local sim_json = (#sim_history == 0) and "[]" or cjson.encode(sim_history)

if idx < 0 then
    return {raw_mask, hist_json, sim_json, tostring(idx)}
end

local new_idx = idx - 1
local new_mask = (new_idx >= 0 and history[new_idx + 1]) and history[new_idx + 1] or ""

redis.call(
    "HSET",
    key,
    "mask_asset_id",
    new_mask,
    "history",
    hist_json,
    "simulated_history",
    sim_json,
    "index",
    tostring(new_idx)
)
redis.call("EXPIRE", key, ttl)
return {new_mask, hist_json, sim_json, tostring(new_idx)}
"""

SELECTION_REDO_LUA = """
local key = KEYS[1]
local ttl = tonumber(ARGV[1])

local raw_hist = redis.call("HGET", key, "history")
local raw_sim = redis.call("HGET", key, "simulated_history")
local raw_idx = redis.call("HGET", key, "index")
local raw_mask = redis.call("HGET", key, "mask_asset_id") or ""

local history = (raw_hist and raw_hist ~= "") and cjson.decode(raw_hist) or {}
local sim_history = (raw_sim and raw_sim ~= "") and cjson.decode(raw_sim) or {}
local idx = tonumber(raw_idx) or -1

local hist_json = (#history == 0) and "[]" or cjson.encode(history)
local sim_json = (#sim_history == 0) and "[]" or cjson.encode(sim_history)

if idx >= #history - 1 then
    return {raw_mask, hist_json, sim_json, tostring(idx)}
end

local new_idx = idx + 1
local new_mask = history[new_idx + 1] or ""

redis.call(
    "HSET",
    key,
    "mask_asset_id",
    new_mask,
    "history",
    hist_json,
    "simulated_history",
    sim_json,
    "index",
    tostring(new_idx)
)
redis.call("EXPIRE", key, ttl)
return {new_mask, hist_json, sim_json, tostring(new_idx)}
"""

SELECTION_CLEAR_LUA = """
local key = KEYS[1]
local ttl = tonumber(ARGV[1])
redis.call(
    "HSET",
    key,
    "mask_asset_id",
    "",
    "history",
    "[]",
    "simulated_history",
    "[]",
    "index",
    "-1"
)
redis.call("EXPIRE", key, ttl)
return {"", "[]", "[]", "-1"}
"""


class SelectionState(BaseModel):
    """Committed selection versions and the current undo/redo pointer."""

    model_config = ConfigDict(extra="forbid")

    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Active mask asset UUID"
    )
    history: list[uuid.UUID] = Field(
        default_factory=list, description="Committed mask asset versions"
    )
    simulated_history: list[bool] = Field(
        default_factory=list, description="Whether each committed mask came from mock"
    )
    index: int = Field(default=-1, description="Current position in the history")

    @property
    def simulated(self) -> bool:
        """Whether the active selection came from the mock provider."""
        return (
            0 <= self.index < len(self.simulated_history)
            and self.simulated_history[self.index]
        )

    @property
    def can_undo(self) -> bool:
        """Whether an active selection can be reverted, including to empty."""
        return self.index >= 0

    @property
    def can_redo(self) -> bool:
        """Whether a newer committed selection exists."""
        return self.index < len(self.history) - 1


async def resolve_mask_asset_id(
    redis_client: aioredis.Redis,
    session_id: uuid.UUID,
    revision_id: uuid.UUID | None,
    explicit: object = None,
) -> uuid.UUID | None:
    """Resolve an explicit mask or the active selection for a revision.

    An explicit mask always wins, even when it cannot be parsed; the active
    selection is only consulted when the tool supplied no mask at all.

    Args:
        redis_client: Active async Redis client.
        session_id: Editing session UUID.
        revision_id: Revision the selection is bound to, if any.
        explicit: Mask asset value supplied by the tool or planner.

    Returns:
        Mask asset UUID, or None when no usable mask exists.
    """
    if explicit:
        try:
            return uuid.UUID(str(explicit))
        except (TypeError, ValueError):
            return None
    if revision_id is None:
        return None
    state = await SelectionService(redis_client).get(session_id, revision_id)
    return state.mask_asset_id


class SelectionService:
    """Read and mutate the selection stack for a session revision."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        """Initialize the service with an active Redis client.

        Args:
            redis_client: Async Redis client used for selection state.
        """
        self.redis = redis_client

    @staticmethod
    def key(session_id: uuid.UUID, revision_id: uuid.UUID) -> str:
        """Build the Redis key for one revision's selection.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.

        Returns:
            Namespaced Redis key.
        """
        return f"selection:{session_id}:{revision_id}"

    async def get(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> SelectionState:
        """Read the stored selection, returning an empty state when absent.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.

        Returns:
            Stored selection state or an empty state.
        """
        data = await cast(
            "Awaitable[dict[str, str]]",
            self.redis.hgetall(self.key(session_id, revision_id)),
        )
        if not data:
            return SelectionState()

        history = [uuid.UUID(value) for value in json.loads(data.get("history", "[]"))]
        simulated_history = [
            bool(value) for value in json.loads(data.get("simulated_history", "[]"))
        ]
        mask_value = data.get("mask_asset_id") or None
        return SelectionState(
            mask_asset_id=uuid.UUID(mask_value) if mask_value else None,
            history=history,
            simulated_history=simulated_history,
            index=int(data.get("index", -1)),
        )

    @staticmethod
    def _state_from_lua_result(result: list[str]) -> SelectionState:
        """Decode the 4-element tuple returned by selection Lua scripts.

        Args:
            result: ``[mask_asset_id, history_json, simulated_history_json, index]``.

        Returns:
            Parsed SelectionState instance.
        """
        mask_raw, history_raw, sim_raw, index_raw = result
        history = [uuid.UUID(value) for value in json.loads(history_raw or "[]")]
        simulated_history = [bool(value) for value in json.loads(sim_raw or "[]")]
        return SelectionState(
            mask_asset_id=uuid.UUID(mask_raw) if mask_raw else None,
            history=history,
            simulated_history=simulated_history,
            index=int(index_raw),
        )

    async def commit(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
        mask_asset_id: uuid.UUID,
        simulated: bool = False,
    ) -> SelectionState:
        """Append a committed mask and drop any redo tail atomically via Lua.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.
            mask_asset_id: Newly committed mask asset UUID.
            simulated: Whether the mask was produced by the mock provider.

        Returns:
            Updated selection state.
        """
        key = self.key(session_id, revision_id)
        if hasattr(self.redis, "eval"):
            raw = await cast(
                "Awaitable[object]",
                self.redis.eval(
                    SELECTION_COMMIT_LUA,
                    1,
                    key,
                    str(mask_asset_id),
                    "1" if simulated else "0",
                    str(MAX_SELECTION_HISTORY),
                    str(SELECTION_TTL_SECONDS),
                ),
            )
            if isinstance(raw, (list, tuple)) and len(raw) == 4:
                return self._state_from_lua_result([str(item) for item in raw])

        current = await self.get(session_id, revision_id)
        history = [
            *current.history[: current.index + 1],
            mask_asset_id,
        ][-MAX_SELECTION_HISTORY:]
        simulated_history = [
            *current.simulated_history[: current.index + 1],
            simulated,
        ][-MAX_SELECTION_HISTORY:]
        return await self._save(
            session_id,
            revision_id,
            SelectionState(
                mask_asset_id=mask_asset_id,
                history=history,
                simulated_history=simulated_history,
                index=len(history) - 1,
            ),
        )

    async def undo(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> SelectionState:
        """Move the selection pointer one version back atomically via Lua.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.

        Returns:
            Updated selection state, unchanged when already at the oldest version.
        """
        key = self.key(session_id, revision_id)
        if hasattr(self.redis, "eval"):
            raw = await cast(
                "Awaitable[object]",
                self.redis.eval(
                    SELECTION_UNDO_LUA,
                    1,
                    key,
                    str(SELECTION_TTL_SECONDS),
                ),
            )
            if isinstance(raw, (list, tuple)) and len(raw) == 4:
                return self._state_from_lua_result([str(item) for item in raw])

        current = await self.get(session_id, revision_id)
        if not current.can_undo:
            return current
        index = current.index - 1
        return await self._save(
            session_id,
            revision_id,
            SelectionState(
                mask_asset_id=current.history[index] if index >= 0 else None,
                history=current.history,
                simulated_history=current.simulated_history,
                index=index,
            ),
        )

    async def redo(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> SelectionState:
        """Move the selection pointer one version forward atomically via Lua.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.

        Returns:
            Updated selection state, unchanged when already at the newest version.
        """
        key = self.key(session_id, revision_id)
        if hasattr(self.redis, "eval"):
            raw = await cast(
                "Awaitable[object]",
                self.redis.eval(
                    SELECTION_REDO_LUA,
                    1,
                    key,
                    str(SELECTION_TTL_SECONDS),
                ),
            )
            if isinstance(raw, (list, tuple)) and len(raw) == 4:
                return self._state_from_lua_result([str(item) for item in raw])

        current = await self.get(session_id, revision_id)
        if not current.can_redo:
            return current
        index = current.index + 1
        return await self._save(
            session_id,
            revision_id,
            SelectionState(
                mask_asset_id=current.history[index],
                history=current.history,
                simulated_history=current.simulated_history,
                index=index,
            ),
        )

    async def clear(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> SelectionState:
        """Clear the active selection mask and reset history atomically via Lua.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.

        Returns:
            Empty selection state with ``mask_asset_id`` reset to ``None``.
        """
        key = self.key(session_id, revision_id)
        if hasattr(self.redis, "eval"):
            raw = await cast(
                "Awaitable[object]",
                self.redis.eval(
                    SELECTION_CLEAR_LUA,
                    1,
                    key,
                    str(SELECTION_TTL_SECONDS),
                ),
            )
            if isinstance(raw, (list, tuple)) and len(raw) == 4:
                return self._state_from_lua_result([str(item) for item in raw])
        return await self._save(session_id, revision_id, SelectionState())

    async def _save(
        self,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
        state: SelectionState,
    ) -> SelectionState:
        """Persist a selection state and refresh its TTL.

        Args:
            session_id: Editing session UUID.
            revision_id: Revision UUID the selection is bound to.
            state: State to persist.

        Returns:
            The persisted state.
        """
        key = self.key(session_id, revision_id)
        await cast(
            "Awaitable[int]",
            self.redis.hset(
                key,
                mapping={
                    "mask_asset_id": (
                        str(state.mask_asset_id) if state.mask_asset_id else ""
                    ),
                    "history": json.dumps([str(value) for value in state.history]),
                    "simulated_history": json.dumps(state.simulated_history),
                    "index": str(state.index),
                },
            ),
        )
        await cast("Awaitable[int]", self.redis.expire(key, SELECTION_TTL_SECONDS))
        return state
