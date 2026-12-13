"""Daily and monthly reports of the clinic."""

from clinic.billing import insurance_share, patient_share, visit_fee
from clinic.models import ClinicError
from clinic.scheduling import Schedule


def daily_report(schedule: Schedule, day: int) -> dict:
    booked = 0
    done = 0
    cancelled = 0
    no_show = 0
    urgent = 0
    income = 0.0
    insurance = 0.0
    by_doctor: dict[str, int] = {}
    for appointment in schedule.appointments.values():
        if appointment.day != day:
            continue
        if appointment.urgent:
            urgent = urgent + 1
        if appointment.status == "booked":
            booked = booked + 1
        elif appointment.status == "done":
            done = done + 1
            doctor = schedule.doctors[appointment.doctor_id]
            patient = schedule.patients[appointment.patient_id]
            fee = visit_fee(appointment, doctor)
            covered = insurance_share(patient, fee, doctor.specialty)
            income = income + fee
            insurance = insurance + covered
            if appointment.doctor_id in by_doctor:
                by_doctor[appointment.doctor_id] = by_doctor[appointment.doctor_id] + 1
            else:
                by_doctor[appointment.doctor_id] = 1
        elif appointment.status == "cancelled":
            cancelled = cancelled + 1
        elif appointment.status == "no_show":
            no_show = no_show + 1
            doctor = schedule.doctors[appointment.doctor_id]
            patient = schedule.patients[appointment.patient_id]
            income = income + patient_share(patient, appointment, doctor)
    return {"day": day, "booked": booked, "done": done, "cancelled": cancelled, "no_show": no_show,
            "urgent": urgent, "income": round(income, 2), "insurance": round(insurance, 2),
            "by_doctor": by_doctor}


def monthly_report(schedule: Schedule, first_day: int, days: int = 30) -> dict:
    if days <= 0:
        raise ClinicError("days must be positive")
    totals = {"booked": 0, "done": 0, "cancelled": 0, "no_show": 0, "urgent": 0, "income": 0.0,
              "insurance": 0.0}
    busiest_day = None
    busiest_count = -1
    by_doctor: dict[str, int] = {}
    for day in range(first_day, first_day + days):
        report = daily_report(schedule, day)
        totals["booked"] = totals["booked"] + report["booked"]
        totals["done"] = totals["done"] + report["done"]
        totals["cancelled"] = totals["cancelled"] + report["cancelled"]
        totals["no_show"] = totals["no_show"] + report["no_show"]
        totals["urgent"] = totals["urgent"] + report["urgent"]
        totals["income"] = totals["income"] + report["income"]
        totals["insurance"] = totals["insurance"] + report["insurance"]
        count = report["done"] + report["no_show"]
        if count > busiest_count:
            busiest_count = count
            busiest_day = day
        for doctor_id in report["by_doctor"]:
            if doctor_id in by_doctor:
                by_doctor[doctor_id] = by_doctor[doctor_id] + report["by_doctor"][doctor_id]
            else:
                by_doctor[doctor_id] = report["by_doctor"][doctor_id]
    totals["income"] = round(totals["income"], 2)
    totals["insurance"] = round(totals["insurance"], 2)
    seen = totals["done"] + totals["no_show"]
    if seen > 0:
        totals["no_show_rate"] = round(totals["no_show"] / seen * 100, 1)
    else:
        totals["no_show_rate"] = 0.0
    totals["busiest_day"] = busiest_day if busiest_count > 0 else None
    totals["by_doctor"] = by_doctor
    return totals


def doctor_load(schedule: Schedule, doctor_id: str, first_day: int, days: int = 7) -> float:
    if doctor_id not in schedule.doctors:
        raise ClinicError("doctor is not known: " + str(doctor_id))
    doctor = schedule.doctors[doctor_id]
    available = 0
    for day in range(first_day, first_day + days):
        if day % 7 in doctor.work_days:
            available = available + (doctor.end_hour - doctor.start_hour) * 60
    if available == 0:
        return 0.0
    used = 0
    for appointment in schedule.appointments.values():
        if appointment.doctor_id == doctor_id and first_day <= appointment.day < first_day + days:
            if appointment.status == "booked" or appointment.status == "done":
                used = used + appointment.minutes
    return round(used / available * 100, 1)


def format_daily_report(report: dict) -> str:
    text = "Day " + str(report["day"]) + "\n"
    text = text + "-" * 32 + "\n"
    text = text + "Booked".ljust(22) + str(report["booked"]).rjust(10) + "\n"
    text = text + "Done".ljust(22) + str(report["done"]).rjust(10) + "\n"
    text = text + "Cancelled".ljust(22) + str(report["cancelled"]).rjust(10) + "\n"
    text = text + "No-show".ljust(22) + str(report["no_show"]).rjust(10) + "\n"
    text = text + "Urgent".ljust(22) + str(report["urgent"]).rjust(10) + "\n"
    text = text + "Income".ljust(22) + ("%.2f" % report["income"]).rjust(10) + "\n"
    text = text + "Insurance".ljust(22) + ("%.2f" % report["insurance"]).rjust(10) + "\n"
    for doctor_id in sorted(report["by_doctor"]):
        text = text + ("  " + doctor_id).ljust(22) + str(report["by_doctor"][doctor_id]).rjust(10) + "\n"
    return text
