"""Visit fees, insurance coverage and invoices."""

from clinic.models import Appointment, ClinicError, Doctor, Patient

BASE_FEES = {"general": 40.0, "pediatrics": 45.0, "cardiology": 90.0, "dermatology": 70.0}


def visit_fee(appointment: Appointment, doctor: Doctor) -> float:
    if doctor.specialty not in BASE_FEES:
        raise ClinicError("specialty is not known: " + str(doctor.specialty))
    fee = BASE_FEES[doctor.specialty] * appointment.minutes / 30
    if appointment.urgent:
        fee = fee * 1.5
    if appointment.hour >= 18 or appointment.hour < 8:
        fee = fee + 20
    if appointment.day % 7 == 5 or appointment.day % 7 == 6:
        fee = fee + 15
    return round(fee, 2)


def insurance_share(patient: Patient, fee: float, specialty: str) -> float:
    if patient.insurance == "premium":
        if specialty == "cardiology":
            share = fee * 0.9
        elif specialty == "dermatology":
            share = fee * 0.6
        else:
            share = fee * 0.8
        if share > 150:
            share = 150.0
    elif patient.insurance == "basic":
        if specialty == "cardiology":
            share = fee * 0.6
        elif specialty == "dermatology":
            share = 0.0
        else:
            share = fee * 0.5
        if share > 60:
            share = 60.0
    else:
        share = 0.0
    if patient.age < 18 and patient.insurance != "none":
        share = share + (fee - share) * 0.5
    return round(share, 2)


def patient_share(patient: Patient, appointment: Appointment, doctor: Doctor) -> float:
    if appointment.status == "cancelled":
        return 0.0
    if appointment.status == "no_show":
        if patient.no_shows >= 2:
            return 30.0
        return 15.0
    fee = visit_fee(appointment, doctor)
    share = insurance_share(patient, fee, doctor.specialty)
    return round(fee - share, 2)


def make_invoice(patient: Patient, appointments: list[Appointment], doctors: dict[str, Doctor],
                 cancel_fees: dict[str, float] | None = None) -> dict:
    lines = []
    total_fee = 0.0
    total_insurance = 0.0
    total_patient = 0.0
    for appointment in sorted(appointments, key=lambda a: (a.day, a.hour, a.appointment_id)):
        if appointment.patient_id != patient.patient_id:
            raise ClinicError("appointment of another patient: " + appointment.appointment_id)
        if appointment.doctor_id not in doctors:
            raise ClinicError("doctor is not known: " + appointment.doctor_id)
        doctor = doctors[appointment.doctor_id]
        if appointment.status == "done":
            fee = visit_fee(appointment, doctor)
            insurance = insurance_share(patient, fee, doctor.specialty)
            to_pay = round(fee - insurance, 2)
        elif appointment.status == "no_show":
            fee = patient_share(patient, appointment, doctor)
            insurance = 0.0
            to_pay = fee
        elif appointment.status == "cancelled":
            fee = 0.0
            if cancel_fees is not None and appointment.appointment_id in cancel_fees:
                fee = cancel_fees[appointment.appointment_id]
            insurance = 0.0
            to_pay = fee
        else:
            continue
        lines.append({"appointment_id": appointment.appointment_id, "status": appointment.status,
                      "fee": fee, "insurance": insurance, "patient": to_pay})
        total_fee = total_fee + fee
        total_insurance = total_insurance + insurance
        total_patient = total_patient + to_pay
    return {"patient_id": patient.patient_id, "lines": lines, "fee": round(total_fee, 2),
            "insurance": round(total_insurance, 2), "patient": round(total_patient, 2)}


def format_invoice(invoice: dict, patient: Patient) -> str:
    text = "Invoice for " + patient.name + " (" + patient.patient_id + ")\n"
    text = text + "-" * 48 + "\n"
    for line in invoice["lines"]:
        text = (text + line["appointment_id"].ljust(10) + line["status"].ljust(10)
                + ("%.2f" % line["fee"]).rjust(10) + ("%.2f" % line["insurance"]).rjust(9)
                + ("%.2f" % line["patient"]).rjust(9) + "\n")
    text = text + "-" * 48 + "\n"
    text = text + "Total fee".ljust(39) + ("%.2f" % invoice["fee"]).rjust(9) + "\n"
    text = text + "Insurance pays".ljust(39) + ("%.2f" % invoice["insurance"]).rjust(9) + "\n"
    text = text + "Patient pays".ljust(39) + ("%.2f" % invoice["patient"]).rjust(9) + "\n"
    return text
