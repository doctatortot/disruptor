"""Schema-level constraints must actually be registered on the tables."""

from app.db.models.station import Station, StationRole
from app.db.models.user import User


def _unique_names(model):
    return {c.name for c in model.__table__.constraints if c.name}


def test_tenant_scoped_unique_constraints_are_registered():
    assert "uq_tenant_email" in _unique_names(User)
    assert "uq_tenant_station_short_name" in _unique_names(Station)
    assert "uq_user_station" in _unique_names(StationRole)
