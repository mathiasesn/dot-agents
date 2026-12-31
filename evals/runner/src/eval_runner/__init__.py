"""The SkillEvaluator ``--env-mode docker-isolated``."""

from skillevaluator.tier3_environments import EnvironmentBackendSpec

BACKEND = EnvironmentBackendSpec(
    import_path="eval_runner.environment:IsolatedDockerEnvironment",
    # Without this a custom mode gets Harbor's stock Claude agent.
    agent_import_paths={"claude-code": "skillevaluator.tier3.harbor.local_agents:SkillEvaluatorClaudeCode"},
    # Harbor refuses unknown --ek options, so runner.py passes the network name this way.
    host_env_vars=frozenset({"EVAL_RUNNER_NETWORK"}),
)
