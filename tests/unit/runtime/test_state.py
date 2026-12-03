"""T16: frozen state machines — legal edges, terminal immutability, blind irreversibility."""
import unittest

from arena.runtime import state


class RunStateTests(unittest.TestCase):
    def test_happy_path_is_fully_legal(self):
        path = [
            "CREATED", "PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
            "CANDIDATES_FROZEN", "VERIFYING", "JUDGING", "VERDICT_FROZEN", "COMPLETED",
        ]
        for source, target in zip(path, path[1:]):
            state.validate_run_transition(source, target)

    def test_terminal_states_never_reopen(self):
        for terminal in state.RUN_TERMINAL:
            for target in state.RUN_STATES:
                if terminal == "BLOCKED" and target == "INTERRUPTED":
                    continue  # documented recovery edge
                with self.assertRaises(state.StateError):
                    state.validate_run_transition(terminal, target)

    def test_illegal_edge_rejected(self):
        for source, target in [
            ("CREATED", "RUNNING"),
            ("RUNNING", "COMPLETED"),
            ("JUDGING", "RUNNING"),
            ("VERDICT_FROZEN", "JUDGING"),
        ]:
            with self.assertRaises(state.StateError):
                state.validate_run_transition(source, target)


class AttemptStateTests(unittest.TestCase):
    def test_lifecycle(self):
        state.validate_attempt_transition("PENDING", "STARTING")
        state.validate_attempt_transition("STARTING", "RUNNING")
        state.validate_attempt_transition("RUNNING", "SUCCEEDED")
        state.validate_attempt_transition("RUNNING", "TIMEOUT")
        with self.assertRaises(state.StateError):
            state.validate_attempt_transition("SUCCEEDED", "RUNNING")

    def test_terminal_attempts_are_immutable(self):
        for terminal in state.ATTEMPT_TERMINAL:
            for target in state.ATTEMPT_STATES:
                with self.assertRaises(state.StateError):
                    state.validate_attempt_transition(terminal, target)


class BlindStateTests(unittest.TestCase):
    def test_sealed_can_reveal_or_compromise(self):
        state.validate_blind_transition("SEALED", "REVEALED")
        state.validate_blind_transition("SEALED", "COMPROMISED")

    def test_revealed_and_compromised_are_irreversible(self):
        for source in ("REVEALED", "COMPROMISED"):
            for target in ("SEALED", "REVEALED", "COMPROMISED"):
                with self.assertRaises(state.StateError):
                    state.validate_blind_transition(source, target)


class DeliveryStateTests(unittest.TestCase):
    def test_skeleton_lifecycle(self):
        state.validate_delivery_transition("DRAFT", "SYNTHESIZING")
        state.validate_delivery_transition("SYNTHESIZING", "VALIDATING")
        state.validate_delivery_transition("VALIDATING", "READY")
        state.validate_delivery_transition("READY", "AWAITING_APPROVAL")
        state.validate_delivery_transition("AWAITING_APPROVAL", "DELIVERED")
        with self.assertRaises(state.StateError):
            state.validate_delivery_transition("DELIVERED", "READY")


if __name__ == "__main__":
    unittest.main()
