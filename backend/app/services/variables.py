from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.crypto import SecretBox
from app.core.errors import conflict, not_found
from app.models import EnvironmentVariable, Project
from app.schemas.api import VariableCreate
from app.services.audit import Actor, record


def _seal(box: SecretBox, variable: EnvironmentVariable, value: str) -> None:
    blob, key_id = box.encrypt(value, variable.encryption_context)
    variable.value_encrypted, variable.encryption_key_id = blob, key_id


def list_variables(db: Session, project: Project) -> Sequence[EnvironmentVariable]:
    return db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.project_id == project.id)
        .order_by(EnvironmentVariable.key, EnvironmentVariable.environment)
    ).all()


def get_variable(db: Session, project: Project, variable_id: uuid.UUID) -> EnvironmentVariable:
    variable = db.get(EnvironmentVariable, variable_id)
    if variable is None or variable.project_id != project.id:
        raise not_found("Variable")
    return variable


def create_variable(
    db: Session, actor: Actor, project: Project, data: VariableCreate, box: SecretBox
) -> EnvironmentVariable:
    variable = EnvironmentVariable(
        id=uuid.uuid4(), project_id=project.id, key=data.key, environment=data.environment
    )
    _seal(box, variable, data.value)
    db.add(variable)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict(
            "variable_exists", f"{data.key} already exists in {data.environment.value}.", "key"
        ) from exc
    summary = f"Added {data.key} ({data.environment.value}) to {project.name}"
    record(db, "variable.created", summary, actor=actor, project=project)
    db.commit()
    db.refresh(variable)
    return variable


def update_variable(
    db: Session,
    actor: Actor,
    project: Project,
    variable: EnvironmentVariable,
    value: str,
    box: SecretBox,
) -> EnvironmentVariable:
    _seal(box, variable, value)
    summary = f"Replaced {variable.key} ({variable.environment.value}) in {project.name}"
    record(db, "variable.updated", summary, actor=actor, project=project)
    db.commit()
    db.refresh(variable)
    return variable


def delete_variable(
    db: Session, actor: Actor, project: Project, variable: EnvironmentVariable
) -> None:
    summary = f"Deleted {variable.key} ({variable.environment.value}) from {project.name}"
    record(db, "variable.deleted", summary, actor=actor, project=project)
    db.delete(variable)
    db.commit()


def count_on_old_keys(db: Session, box: SecretBox) -> int:
    query = select(func.count(EnvironmentVariable.id)).where(
        EnvironmentVariable.encryption_key_id != box.primary_id
    )
    return db.scalar(query) or 0


def rotate_keys(db: Session, box: SecretBox) -> int:
    """Re-encrypt every value that an older key sealed. All or nothing."""
    variables = db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.encryption_key_id != box.primary_id)
        .with_for_update()
    ).all()
    for variable in variables:
        value = box.decrypt(
            variable.value_encrypted, variable.encryption_key_id, variable.encryption_context
        )
        _seal(box, variable, value)
    if variables:
        record(db, "platform.keys_rotated", f"Re-encrypted {len(variables)} variables")
    db.commit()
    return len(variables)
