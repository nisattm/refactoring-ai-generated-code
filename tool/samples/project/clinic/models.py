"""Patients, doctors and appointments of the clinic."""

from dataclasses import dataclass, field

SPECIALTIES = ("general", "pediatrics", "cardiology", "dermatology")
STATUSES = ("booked", "cancelled", "done", "no_show")


class ClinicError(ValueError):
    """Raised when a clinic operation is not allowed."""


@dataclass
class Patient:
    patient_id: str
    name: str
    age: int
    insurance: str = "none"
    no_shows: int = 0


@dataclass
class Doctor:
    doctor_id: str
    name: str
    specialty: str
    work_days: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])
    start_hour: int = 9
    end_hour: int = 17


@dataclass
class Appointment:
    appointment_id: str
    patient_id: str
    doctor_id: str
    day: int
    hour: int
    minutes: int = 30
    status: str = "booked"
    urgent: bool = False


def check_patient(patient: Patient) -> None:
    if patient.patient_id is None or patient.patient_id.strip() == "":
        raise ClinicError("patient_id is empty")
    if patient.name is None or patient.name.strip() == "":
        raise ClinicError("patient name is empty")
    if patient.age < 0 or patient.age > 120:
        raise ClinicError("age must be between 0 and 120")
    if patient.insurance not in ("none", "basic", "premium"):
        raise ClinicError("insurance is not known: " + str(patient.insurance))


def check_doctor(doctor: Doctor) -> None:
    if doctor.doctor_id is None or doctor.doctor_id.strip() == "":
        raise ClinicError("doctor_id is empty")
    if doctor.name is None or doctor.name.strip() == "":
        raise ClinicError("doctor name is empty")
    if doctor.specialty not in SPECIALTIES:
        raise ClinicError("specialty is not known: " + str(doctor.specialty))
    if doctor.start_hour < 0 or doctor.end_hour > 24 or doctor.start_hour >= doctor.end_hour:
        raise ClinicError("working hours are not valid")
    for day in doctor.work_days:
        if day < 0 or day > 6:
            raise ClinicError("work day must be between 0 and 6")
