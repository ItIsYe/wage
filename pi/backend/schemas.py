from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class RunIn(BaseModel):
    protocol_version: int = Field(default=1)
    device_id: str = Field(min_length=1, max_length=64)
    boot_id: int
    run_number: int = Field(ge=0)
    event_id: str = Field(min_length=1, max_length=128)
    time_ms: int = Field(ge=0)
    start_weight_g: float
    min_weight_g: float | None = None
    start_drop_threshold_g: float | None = None
    stop_rise_threshold_g: float | None = None
    status: str = Field(default="ok", max_length=32)
    firmware_version: str = Field(max_length=64)
    queue_depth: int | None = Field(default=None, ge=0)
    # So lange liegt die Messung beim Absenden zurueck (die Waage puffert Laeufe, wenn der Pi offline ist).
    age_ms: int | None = Field(default=None, ge=0)


class RunBatchIn(BaseModel):
    runs: list[RunIn]


class RunUpdate(BaseModel):
    person_id: int | None = None
    note: str | None = Field(default=None, max_length=200)


class HeartbeatIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    firmware_version: str = Field(default="", max_length=64)
    boot_id: int | None = None
    queue_depth: int | None = Field(default=None, ge=0)
    # Firmware kennt den Umzug in ein geaendertes Waage-WLAN (Version) und dessen Zustand (0/1/2)
    wifi_switch: int | None = None
    wifi_switch_state: int | None = None


class ManualRunIn(BaseModel):
    start_weight_g: float = Field(gt=0)
    time_ms: int = Field(default=0, ge=0)
    person_id: int | None = None
    received_at: datetime | None = None
    note: str = Field(default="", max_length=200)
    status: Literal["ok", "manual", "error"] = "manual"


class DebugModeIn(BaseModel):
    enabled: bool


class PersonCreate(BaseModel):
    name: str
    activate: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name darf nicht leer sein")
        return value


class PersonUpdate(BaseModel):
    name: str
    tags: str = ""
    note: str = ""

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name darf nicht leer sein")
        return value


class NetworkConfigIn(BaseModel):
    network_mode: str | None = None
    ap_ssid: str | None = None
    ap_password: str | None = None
    ap_ip: str | None = None
    ap_channel: str | None = None
    # aeltere Oberflaechen: bearbeitet das ausgewaehlte WLAN
    client_ssid: str | None = None
    client_password: str | None = None

class WifiNetworkIn(BaseModel):
    ssid: str | None = None
    password: str | None = None      # leer = beim Bearbeiten behalten
    security: str | None = None      # auto | wpa-psk | sae | open
    hidden: bool | None = None


class WifiTestIn(BaseModel):
    ssid: str
    password: str | None = None      # leer + id: gespeichertes Passwort dieses Eintrags
    security: str | None = None
    hidden: bool | None = None
    id: str | None = None


class NetworkApplyIn(BaseModel):
    # Waage-WLAN aendern, obwohl die Waage nicht mitziehen kann (aus, alte Firmware, IP geaendert)
    confirm_without_scale: bool = False
