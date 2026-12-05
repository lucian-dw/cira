"""Deterministic ordering of agent_intents in SessionStore.snapshot()."""

import tempfile
import unittest
from pathlib import Path

from cira.agent.messages import ToolCall
from cira.agent.session import SessionStore


class TestIntentOrdering(unittest.TestCase):
    def test_parallel_group_intents_ordered_deterministically_on_timestamp_tie(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp))
            session_id = "sess-intent-order"
            store.ensure(session_id)
            turn_id = store.start_turn(session_id, "simulated", "test-model")
            group_id = "grp-parallel-1"

            # Insert parallel tool calls out of call_index order to simulate concurrent dispatch.
            specs = [
                (2, "call-2", "read_file", {"path": "configs/ct_sparse60.yaml"}),
                (0, "call-0", "discover_algorithms", {"library_id": "ct"}),
                (3, "call-3", "describe_catalog_algorithm", {"algorithm_id": "tv_fista"}),
                (1, "call-1", "list_datasets", {}),
            ]
            intent_ids = []
            for call_index, call_id, tool_name, arguments in specs:
                intent_id = store.intent(
                    session_id,
                    turn_id,
                    group_id,
                    ToolCall(call_id, tool_name, arguments),
                    arguments,
                    call_index=call_index,
                )
                intent_ids.append(intent_id)

            # Force identical created timestamps (common on Windows timer resolution).
            with store.connect() as db:
                db.execute(
                    "UPDATE agent_intents SET created = ? WHERE session_id = ? AND group_id = ?",
                    (1700000000.0, session_id, group_id),
                )

            snapshot = store.snapshot(session_id)
            intents = snapshot["intents"]
            self.assertEqual(len(intents), 4)

            # snapshot() orders newest-first: created DESC, call_index DESC.
            self.assertEqual(
                [row["call_index"] for row in intents],
                [3, 2, 1, 0],
            )
            self.assertEqual(
                [row["call_id"] for row in intents],
                ["call-3", "call-2", "call-1", "call-0"],
            )
            for row in intents:
                self.assertEqual(row["group_id"], group_id)
                self.assertIn("call_id", row)
                self.assertIn("call_index", row)
                self.assertIsInstance(row["call_index"], int)

            # Ascending frontend sort (created ASC, call_index ASC) restores exact tool_calls order.
            chronological = sorted(
                intents,
                key=lambda row: (row["created"], row["call_index"] or 0),
            )
            self.assertEqual(
                [row["call_id"] for row in chronological],
                ["call-0", "call-1", "call-2", "call-3"],
            )
            self.assertEqual(
                [row["tool"] for row in chronological],
                [
                    "discover_algorithms",
                    "list_datasets",
                    "read_file",
                    "describe_catalog_algorithm",
                ],
            )

    def test_multiple_groups_order_by_created_desc_then_call_index_desc(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp))
            session_id = "sess-multi-group"
            store.ensure(session_id)
            turn_id = store.start_turn(session_id, "simulated", "test-model")

            for group_id, created, calls in [
                ("grp-early", 1700000010.0, [(0, "e0", "list_files"), (1, "e1", "read_file")]),
                ("grp-late", 1700000020.0, [(1, "l1", "run_command"), (0, "l0", "edit_file")]),
            ]:
                for call_index, call_id, tool_name in calls:
                    store.intent(
                        session_id,
                        turn_id,
                        group_id,
                        ToolCall(call_id, tool_name, {}),
                        {},
                        call_index=call_index,
                    )
                with store.connect() as db:
                    db.execute(
                        "UPDATE agent_intents SET created = ? WHERE session_id = ? AND group_id = ?",
                        (created, session_id, group_id),
                    )

            intents = store.snapshot(session_id)["intents"]
            self.assertEqual(
                [(row["group_id"], row["call_id"], row["call_index"]) for row in intents],
                [
                    ("grp-late", "l1", 1),
                    ("grp-late", "l0", 0),
                    ("grp-early", "e1", 1),
                    ("grp-early", "e0", 0),
                ],
            )

            limited = store.snapshot(session_id, limit=2)["intents"]
            self.assertEqual(
                [(row["group_id"], row["call_id"], row["call_index"]) for row in limited],
                [("grp-late", "l1", 1), ("grp-late", "l0", 0)],
            )


if __name__ == "__main__":
    unittest.main()
