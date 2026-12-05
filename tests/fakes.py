"""Test doubles shared by M8/M9 tests (a tiny in-memory stand-in for the Kubernetes AppsV1Api)."""

from types import SimpleNamespace


def make_deployment(name, profile="LEGACY", namespace="crypto-testbed", role="workload"):
    container = SimpleNamespace(
        name=name,
        env=[
            SimpleNamespace(name="SERVICE_NAME", value=name),
            SimpleNamespace(name="CRYPTO_PROFILE", value=profile),
        ],
    )
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            namespace=namespace,
            generation=1,
            labels={"app": name, "role": role, "crypto.agility/capability": profile},
        ),
        spec=SimpleNamespace(replicas=1, template=SimpleNamespace(spec=SimpleNamespace(containers=[container]))),
        status=SimpleNamespace(updated_replicas=1, available_replicas=1, observed_generation=1),
    )


class FakeAppsV1Api:
    """Implements the 4 AppsV1Api calls the executor uses, applying patches like a strategic merge."""

    def __init__(self, deployments, rollout_completes=True):
        self.deployments = {(d.metadata.namespace, d.metadata.name): d for d in deployments}
        self.rollout_completes = rollout_completes
        self.patches = []

    def list_namespaced_deployment(self, namespace, limit=None):
        return SimpleNamespace(items=[d for (ns, _), d in self.deployments.items() if ns == namespace])

    def read_namespaced_deployment(self, name, namespace):
        try:
            return self.deployments[(namespace, name)]
        except KeyError:
            raise RuntimeError(f"deployments.apps \"{name}\" not found")

    def patch_namespaced_deployment(self, name, namespace, body):
        self.patches.append((namespace, name, body))
        dep = self.read_namespaced_deployment(name, namespace)
        for c_patch in body["spec"]["template"]["spec"]["containers"]:
            container = next(c for c in dep.spec.template.spec.containers if c.name == c_patch["name"])
            for e in c_patch.get("env", []):
                existing = next((x for x in container.env if x.name == e["name"]), None)
                if existing:
                    existing.value = e["value"]
                else:
                    container.env.append(SimpleNamespace(name=e["name"], value=e["value"]))
        dep.metadata.labels.update(body.get("metadata", {}).get("labels", {}))
        dep.metadata.generation += 1
        if self.rollout_completes:
            dep.status.observed_generation = dep.metadata.generation
        return dep

    def env(self, name, key, namespace="crypto-testbed"):
        dep = self.read_namespaced_deployment(name, namespace)
        for e in dep.spec.template.spec.containers[0].env:
            if e.name == key:
                return e.value
        return None
