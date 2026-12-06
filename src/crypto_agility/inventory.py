"""
Inventory Management Service.

Handles persistence, updating, and querying of discovered environments, services, endpoints, and crypto observations.
"""

import logging
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import select

from crypto_agility.models import (
    Environment,
    Service,
    ServiceEndpoint,
    CryptoObservation,
    Dependency,
)
from crypto_agility.schemas import (
    DiscoveryReportSchema,
    ServiceInventoryResponse,
    ServiceEndpointSchema,
    CryptoObservationSchema,
)

logger = logging.getLogger(__name__)


class InventoryService:
    """Service layer managing persistence of discovered assets to PostgreSQL."""

    def sync_discovery_report(
        self, db: Session, report: DiscoveryReportSchema, keep_profiles: bool = False
    ) -> List[Service]:
        """
        Synchronizes a discovery report into the database:
        - Upserts Environment
        - Upserts Services, Endpoints, Observations, and Dependencies
        """
        # 1. Upsert Environment
        env = (
            db.query(Environment)
            .filter(Environment.name == report.environment)
            .first()
        )
        if not env:
            env = Environment(
                name=report.environment,
                namespace=report.namespace,
                env_type="kubernetes",
            )
            db.add(env)
            db.flush()

        persisted_services: List[Service] = []
        name_to_service_map = {}

        # 2. Upsert Services & Endpoints
        for disc in report.services:
            svc = (
                db.query(Service)
                .filter(
                    Service.environment_id == env.id,
                    Service.name == disc.name,
                    Service.namespace == disc.namespace,
                )
                .first()
            )
            if not svc:
                svc = Service(
                    environment_id=env.id,
                    name=disc.name,
                    namespace=disc.namespace,
                    workload_type=disc.workload_type,
                    crypto_profile=disc.crypto_profile,
                    migration_state=disc.migration_state,
                    tls_enabled=disc.tls_enabled,
                    criticality=disc.criticality,
                    labels=disc.labels,
                )
                db.add(svc)
                db.flush()
            else:
                if not keep_profiles:
                    svc.crypto_profile = disc.crypto_profile
                svc.criticality = disc.criticality
                svc.labels = disc.labels
                svc.tls_enabled = disc.tls_enabled

            # Replace endpoints
            db.query(ServiceEndpoint).filter(ServiceEndpoint.service_id == svc.id).delete()
            for ep in disc.endpoints:
                endpoint_model = ServiceEndpoint(
                    service_id=svc.id,
                    port=ep.port,
                    protocol=ep.protocol,
                    path=ep.path,
                    is_tls=ep.is_tls,
                )
                db.add(endpoint_model)

            # Record observations
            for obs in disc.observations:
                obs_model = CryptoObservation(
                    service_id=svc.id,
                    endpoint_url=obs.endpoint_url,
                    tls_version=obs.tls_version,
                    cipher_suite=obs.cipher_suite,
                    key_exchange=obs.key_exchange,
                    pqc_status=obs.pqc_status,
                    certificate_subject=obs.certificate_subject,
                    certificate_issuer=obs.certificate_issuer,
                    certificate_expiry=obs.certificate_expiry,
                    supported_protocols=obs.supported_protocols,
                    raw_probe_data=obs.raw_probe_data,
                )
                db.add(obs_model)

            persisted_services.append(svc)
            name_to_service_map[svc.name] = (svc, disc.downstream_dependencies)

        # 3. Synchronize Dependencies
        for src_name, (src_svc, downstream_urls) in name_to_service_map.items():
            db.query(Dependency).filter(Dependency.source_service_id == src_svc.id).delete()
            for target_url in downstream_urls:
                # Resolve target service by name inside URL (e.g. http://service-b:8080/api -> service-b)
                target_name = (
                    target_url.split("://")[-1].split(":")[0].split(".")[0].strip()
                )
                if target_name in name_to_service_map:
                    target_svc, _ = name_to_service_map[target_name]
                    dep_model = Dependency(
                        source_service_id=src_svc.id,
                        target_service_id=target_svc.id,
                        target_endpoint=target_url,
                        protocol="HTTPS" if target_url.startswith("https") else "HTTP",
                        is_tls=target_url.startswith("https"),
                    )
                    db.add(dep_model)

        db.commit()
        return persisted_services

    def list_services(self, db: Session) -> List[ServiceInventoryResponse]:
        """Returns all inventory services formatted for API consumption."""
        services = db.query(Service).all()
        results = []
        for s in services:
            endpoints = [
                ServiceEndpointSchema(
                    port=ep.port,
                    protocol=ep.protocol,
                    path=ep.path,
                    is_tls=ep.is_tls,
                )
                for ep in s.endpoints
            ]
            observations = [
                CryptoObservationSchema(
                    endpoint_url=obs.endpoint_url,
                    tls_version=obs.tls_version,
                    cipher_suite=obs.cipher_suite,
                    key_exchange=obs.key_exchange,
                    pqc_status=obs.pqc_status,
                    certificate_subject=obs.certificate_subject,
                    certificate_issuer=obs.certificate_issuer,
                    certificate_expiry=obs.certificate_expiry,
                    supported_protocols=obs.supported_protocols or [],
                    raw_probe_data=obs.raw_probe_data or {},
                    observed_at=obs.observed_at,
                )
                for obs in s.observations
            ]
            downstream_targets = [dep.target_service.name for dep in s.dependencies if dep.target_service]

            results.append(
                ServiceInventoryResponse(
                    id=s.id,
                    environment_id=s.environment_id,
                    name=s.name,
                    namespace=s.namespace,
                    workload_type=s.workload_type,
                    crypto_profile=s.crypto_profile,
                    migration_state=s.migration_state,
                    tls_enabled=s.tls_enabled,
                    criticality=s.criticality,
                    labels=s.labels or {},
                    endpoints=endpoints,
                    observations=observations,
                    downstream_targets=downstream_targets,
                    created_at=s.created_at,
                    updated_at=s.updated_at,
                )
            )
        return results

    def get_service_by_id(
        self, db: Session, service_id: str
    ) -> Optional[ServiceInventoryResponse]:
        """Returns single service inventory entry by ID."""
        s = db.query(Service).filter(Service.id == service_id).first()
        if not s:
            return None

        endpoints = [
            ServiceEndpointSchema(
                port=ep.port,
                protocol=ep.protocol,
                path=ep.path,
                is_tls=ep.is_tls,
            )
            for ep in s.endpoints
        ]
        observations = [
            CryptoObservationSchema(
                endpoint_url=obs.endpoint_url,
                tls_version=obs.tls_version,
                cipher_suite=obs.cipher_suite,
                key_exchange=obs.key_exchange,
                pqc_status=obs.pqc_status,
                certificate_subject=obs.certificate_subject,
                certificate_issuer=obs.certificate_issuer,
                certificate_expiry=obs.certificate_expiry,
                supported_protocols=obs.supported_protocols or [],
                raw_probe_data=obs.raw_probe_data or {},
                observed_at=obs.observed_at,
            )
            for obs in s.observations
        ]
        downstream_targets = [dep.target_service.name for dep in s.dependencies if dep.target_service]

        return ServiceInventoryResponse(
            id=s.id,
            environment_id=s.environment_id,
            name=s.name,
            namespace=s.namespace,
            workload_type=s.workload_type,
            crypto_profile=s.crypto_profile,
            migration_state=s.migration_state,
            tls_enabled=s.tls_enabled,
            criticality=s.criticality,
            labels=s.labels or {},
            endpoints=endpoints,
            observations=observations,
            downstream_targets=downstream_targets,
            created_at=s.created_at,
            updated_at=s.updated_at,
        )


inventory_service = InventoryService()
