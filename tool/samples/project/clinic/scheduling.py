"""Booking, moving and cancelling appointments."""

from clinic.models import Appointment, ClinicError, Doctor, Patient, check_doctor, check_patient


class Schedule:
    def __init__(self):
        self.patients: dict[str, Patient] = {}
        self.doctors: dict[str, Doctor] = {}
        self.appointments: dict[str, Appointment] = {}
        self.next_number = 1

    def add_patient(self, patient: Patient) -> None:
        check_patient(patient)
        if patient.patient_id in self.patients:
            raise ClinicError("patient exists: " + patient.patient_id)
        self.patients[patient.patient_id] = patient

    def add_doctor(self, doctor: Doctor) -> None:
        check_doctor(doctor)
        if doctor.doctor_id in self.doctors:
            raise ClinicError("doctor exists: " + doctor.doctor_id)
        self.doctors[doctor.doctor_id] = doctor

    def is_free(self, doctor_id: str, day: int, hour: int, minutes: int) -> bool:
        start = hour * 60
        end = start + minutes
        for appointment in self.appointments.values():
            if appointment.doctor_id == doctor_id and appointment.day == day:
                if appointment.status == "booked" or appointment.status == "done":
                    other_start = appointment.hour * 60
                    other_end = other_start + appointment.minutes
                    if start < other_end and other_start < end:
                        return False
        return True

    def book(self, patient_id: str, doctor_id: str, day: int, hour: int, minutes: int = 30,
             urgent: bool = False) -> Appointment:
        if patient_id not in self.patients:
            raise ClinicError("patient is not known: " + str(patient_id))
        if doctor_id not in self.doctors:
            raise ClinicError("doctor is not known: " + str(doctor_id))
        patient = self.patients[patient_id]
        doctor = self.doctors[doctor_id]
        if day < 0:
            raise ClinicError("day is negative")
        if minutes not in (15, 30, 45, 60):
            raise ClinicError("minutes must be 15, 30, 45 or 60")
        if doctor.specialty == "pediatrics" and patient.age >= 18:
            raise ClinicError("pediatrics is for patients under 18")
        if not urgent:
            if day % 7 not in doctor.work_days:
                raise ClinicError("the doctor does not work on this day")
            if hour < doctor.start_hour or hour * 60 + minutes > doctor.end_hour * 60:
                raise ClinicError("outside the working hours of the doctor")
            if patient.no_shows >= 3:
                raise ClinicError("patient has 3 or more no-shows and can only book urgent visits")
        else:
            if hour < 0 or hour > 23:
                raise ClinicError("hour must be between 0 and 23")
        if not self.is_free(doctor_id, day, hour, minutes):
            raise ClinicError("the doctor is not free at this time")
        for appointment in self.appointments.values():
            if appointment.patient_id == patient_id and appointment.day == day:
                if appointment.status == "booked" and appointment.doctor_id == doctor_id:
                    raise ClinicError("patient already has an appointment with this doctor on this day")
        appointment_id = "A" + str(self.next_number).zfill(4)
        self.next_number = self.next_number + 1
        appointment = Appointment(appointment_id=appointment_id, patient_id=patient_id, doctor_id=doctor_id,
                                  day=day, hour=hour, minutes=minutes, urgent=urgent)
        self.appointments[appointment_id] = appointment
        return appointment

    def cancel(self, appointment_id: str, today: int) -> float:
        if appointment_id not in self.appointments:
            raise ClinicError("appointment is not known: " + str(appointment_id))
        appointment = self.appointments[appointment_id]
        if appointment.status != "booked":
            raise ClinicError("only booked appointments can be cancelled")
        if today > appointment.day:
            raise ClinicError("the appointment is in the past")
        appointment.status = "cancelled"
        if appointment.urgent:
            return 0.0
        if appointment.day - today >= 2:
            return 0.0
        elif appointment.day - today == 1:
            return 10.0
        else:
            return 25.0

    def move(self, appointment_id: str, day: int, hour: int) -> Appointment:
        if appointment_id not in self.appointments:
            raise ClinicError("appointment is not known: " + str(appointment_id))
        old = self.appointments[appointment_id]
        if old.status != "booked":
            raise ClinicError("only booked appointments can be moved")
        old.status = "cancelled"
        try:
            new = self.book(old.patient_id, old.doctor_id, day, hour, old.minutes, old.urgent)
        except ClinicError:
            old.status = "booked"
            raise
        return new

    def finish_day(self, day: int, attended: list[str]) -> int:
        no_shows = 0
        for appointment in self.appointments.values():
            if appointment.day == day and appointment.status == "booked":
                if appointment.appointment_id in attended:
                    appointment.status = "done"
                else:
                    appointment.status = "no_show"
                    self.patients[appointment.patient_id].no_shows = (
                        self.patients[appointment.patient_id].no_shows + 1)
                    no_shows = no_shows + 1
        return no_shows

    def free_slots(self, doctor_id: str, day: int, minutes: int = 30) -> list[int]:
        if doctor_id not in self.doctors:
            raise ClinicError("doctor is not known: " + str(doctor_id))
        doctor = self.doctors[doctor_id]
        slots = []
        if day % 7 not in doctor.work_days:
            return slots
        start = doctor.start_hour * 60
        while start + minutes <= doctor.end_hour * 60:
            hour = start // 60
            if start % 60 == 0 and self.is_free(doctor_id, day, hour, minutes):
                slots.append(hour)
            start = start + 60
        return slots

    def appointments_of(self, patient_id: str) -> list[Appointment]:
        result = []
        for appointment in self.appointments.values():
            if appointment.patient_id == patient_id:
                result.append(appointment)
        return sorted(result, key=lambda a: (a.day, a.hour, a.appointment_id))
