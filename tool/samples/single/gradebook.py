"""Course gradebook (trial code for the refactoring tool).

Keeps students, assignments and submissions of one course, computes weighted
final scores with late penalties and dropped quizzes, letter grades, class
statistics and curves, and reads and writes CSV text. Standard library only,
no input or output: CSV is passed in and returned as strings.

Written on purpose in the style of generated code: one large class, long
methods, deep nesting, repeated validation and report code and magic numbers,
so that it is something to refactor. Every method is deterministic, so that
characterization tests can pin it.
"""

from dataclasses import dataclass

CATEGORIES = ("homework", "quiz", "project", "exam")
DEFAULT_WEIGHTS = {"homework": 0.25, "quiz": 0.15, "project": 0.25, "exam": 0.35}


class GradebookError(ValueError):
    """Raised when a gradebook operation is not allowed."""


@dataclass
class Student:
    student_id: str
    name: str
    email: str
    year: int = 1


@dataclass
class Assignment:
    assignment_id: str
    title: str
    category: str
    max_points: float
    due_day: int


@dataclass
class Submission:
    student_id: str
    assignment_id: str
    points: float
    submitted_day: int
    excused: bool = False


class Gradebook:
    def __init__(self, course: str, weights: dict[str, float] | None = None):
        if course is None or course.strip() == "":
            raise GradebookError("course is empty")
        self.course = course.strip()
        self.students: dict[str, Student] = {}
        self.assignments: dict[str, Assignment] = {}
        self.submissions: dict[tuple[str, str], Submission] = {}
        self.weights = dict(DEFAULT_WEIGHTS)
        if weights is not None:
            self.set_weights(weights)

    def set_weights(self, weights: dict[str, float]) -> None:
        total = 0.0
        for key in weights:
            if key not in CATEGORIES:
                raise GradebookError("category is not known: " + str(key))
            if weights[key] < 0:
                raise GradebookError("weight is negative: " + key)
            total = total + weights[key]
        if abs(total - 1.0) > 0.001:
            raise GradebookError("weights must add up to 1, not " + str(round(total, 3)))
        new_weights = {}
        for key in CATEGORIES:
            if key in weights:
                new_weights[key] = weights[key]
            else:
                new_weights[key] = 0.0
        self.weights = new_weights

    def add_student(self, student_id: str, name: str, email: str, year: int = 1) -> Student:
        if student_id is None or student_id.strip() == "":
            raise GradebookError("student_id is empty")
        if student_id in self.students:
            raise GradebookError("student exists: " + student_id)
        if name is None or name.strip() == "":
            raise GradebookError("name is empty")
        if email is None or "@" not in email or email.startswith("@") or email.endswith("@"):
            raise GradebookError("email is not valid: " + str(email))
        if year < 1 or year > 6:
            raise GradebookError("year must be between 1 and 6")
        for other in self.students.values():
            if other.email.lower() == email.lower():
                raise GradebookError("email is used by " + other.student_id)
        student = Student(student_id=student_id, name=name.strip(), email=email.lower(), year=year)
        self.students[student_id] = student
        return student

    def remove_student(self, student_id: str) -> int:
        if student_id not in self.students:
            raise GradebookError("student is not known: " + str(student_id))
        del self.students[student_id]
        removed = 0
        for key in list(self.submissions.keys()):
            if key[0] == student_id:
                del self.submissions[key]
                removed = removed + 1
        return removed

    def add_assignment(self, assignment_id: str, title: str, category: str, max_points: float,
                       due_day: int) -> Assignment:
        if assignment_id is None or assignment_id.strip() == "":
            raise GradebookError("assignment_id is empty")
        if assignment_id in self.assignments:
            raise GradebookError("assignment exists: " + assignment_id)
        if title is None or title.strip() == "":
            raise GradebookError("title is empty")
        if category not in CATEGORIES:
            raise GradebookError("category is not known: " + str(category))
        if max_points <= 0:
            raise GradebookError("max_points must be positive")
        if due_day < 0:
            raise GradebookError("due_day is negative")
        assignment = Assignment(assignment_id=assignment_id, title=title.strip(), category=category,
                                max_points=max_points, due_day=due_day)
        self.assignments[assignment_id] = assignment
        return assignment

    def record_submission(self, student_id: str, assignment_id: str, points: float, submitted_day: int,
                          excused: bool = False) -> Submission:
        if student_id not in self.students:
            raise GradebookError("student is not known: " + str(student_id))
        if assignment_id not in self.assignments:
            raise GradebookError("assignment is not known: " + str(assignment_id))
        assignment = self.assignments[assignment_id]
        if points < 0:
            raise GradebookError("points are negative")
        if points > assignment.max_points * 1.1:
            raise GradebookError("points are above the maximum with bonus")
        if submitted_day < 0:
            raise GradebookError("submitted_day is negative")
        key = (student_id, assignment_id)
        if key in self.submissions:
            old = self.submissions[key]
            if old.submitted_day > submitted_day:
                raise GradebookError("a later submission is already recorded")
        submission = Submission(student_id=student_id, assignment_id=assignment_id, points=points,
                                submitted_day=submitted_day, excused=excused)
        self.submissions[key] = submission
        return submission

    def percentage_for(self, student_id: str, assignment_id: str) -> float | None:
        if student_id not in self.students:
            raise GradebookError("student is not known: " + str(student_id))
        if assignment_id not in self.assignments:
            raise GradebookError("assignment is not known: " + str(assignment_id))
        assignment = self.assignments[assignment_id]
        key = (student_id, assignment_id)
        if key not in self.submissions:
            return 0.0
        submission = self.submissions[key]
        if submission.excused:
            return None
        percentage = submission.points / assignment.max_points * 100
        late_days = submission.submitted_day - assignment.due_day
        if late_days > 0:
            if assignment.category == "exam":
                percentage = 0.0
            elif late_days > 7:
                percentage = 0.0
            elif assignment.category == "project":
                percentage = percentage - late_days * 5
            else:
                percentage = percentage - late_days * 10
        if percentage < 0:
            percentage = 0.0
        if percentage > 110:
            percentage = 110.0
        return round(percentage, 2)

    def category_average(self, student_id: str, category: str) -> float | None:
        if category not in CATEGORIES:
            raise GradebookError("category is not known: " + str(category))
        scores = []
        for assignment in self.assignments.values():
            if assignment.category == category:
                value = self.percentage_for(student_id, assignment.assignment_id)
                if value is not None:
                    scores.append(value)
        if len(scores) == 0:
            return None
        if category == "quiz" and len(scores) >= 4:
            lowest = scores[0]
            for value in scores:
                if value < lowest:
                    lowest = value
            scores.remove(lowest)
        total = 0.0
        for value in scores:
            total = total + value
        return round(total / len(scores), 2)

    def final_score(self, student_id: str) -> float | None:
        if student_id not in self.students:
            raise GradebookError("student is not known: " + str(student_id))
        weighted = 0.0
        used_weight = 0.0
        for category in CATEGORIES:
            weight = self.weights[category]
            if weight == 0:
                continue
            average = self.category_average(student_id, category)
            if average is None:
                continue
            weighted = weighted + average * weight
            used_weight = used_weight + weight
        if used_weight == 0:
            return None
        return round(weighted / used_weight, 2)

    def letter_grade(self, score: float | None) -> str:
        if score is None:
            return "I"
        if score >= 93:
            return "A"
        elif score >= 90:
            return "A-"
        elif score >= 87:
            return "B+"
        elif score >= 83:
            return "B"
        elif score >= 80:
            return "B-"
        elif score >= 77:
            return "C+"
        elif score >= 73:
            return "C"
        elif score >= 70:
            return "C-"
        elif score >= 60:
            return "D"
        else:
            return "F"

    def grade_points(self, letter: str) -> float:
        if letter == "A":
            return 4.0
        elif letter == "A-":
            return 3.7
        elif letter == "B+":
            return 3.3
        elif letter == "B":
            return 3.0
        elif letter == "B-":
            return 2.7
        elif letter == "C+":
            return 2.3
        elif letter == "C":
            return 2.0
        elif letter == "C-":
            return 1.7
        elif letter == "D":
            return 1.0
        elif letter == "F":
            return 0.0
        else:
            raise GradebookError("letter is not known: " + str(letter))

    def assignment_statistics(self, assignment_id: str) -> dict:
        if assignment_id not in self.assignments:
            raise GradebookError("assignment is not known: " + str(assignment_id))
        values = []
        for student_id in self.students:
            value = self.percentage_for(student_id, assignment_id)
            if value is not None:
                values.append(value)
        if len(values) == 0:
            return {"count": 0, "mean": None, "median": None, "stdev": None, "min": None, "max": None}
        total = 0.0
        for value in values:
            total = total + value
        mean = total / len(values)
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2 == 1:
            median = ordered[middle]
        else:
            median = (ordered[middle - 1] + ordered[middle]) / 2
        squares = 0.0
        for value in values:
            squares = squares + (value - mean) * (value - mean)
        if len(values) > 1:
            stdev = (squares / (len(values) - 1)) ** 0.5
        else:
            stdev = 0.0
        return {"count": len(values), "mean": round(mean, 2), "median": round(median, 2),
                "stdev": round(stdev, 2), "min": ordered[0], "max": ordered[-1]}

    def curve_assignment(self, assignment_id: str, target_mean: float) -> float:
        if target_mean <= 0 or target_mean > 100:
            raise GradebookError("target_mean must be in (0, 100]")
        stats = self.assignment_statistics(assignment_id)
        if stats["count"] == 0:
            return 0.0
        if stats["mean"] >= target_mean:
            return 0.0
        assignment = self.assignments[assignment_id]
        shift = (target_mean - stats["mean"]) / 100 * assignment.max_points
        if shift > assignment.max_points * 0.15:
            shift = assignment.max_points * 0.15
        for key in self.submissions:
            if key[1] == assignment_id:
                submission = self.submissions[key]
                if not submission.excused:
                    new_points = submission.points + shift
                    if new_points > assignment.max_points * 1.1:
                        new_points = assignment.max_points * 1.1
                    submission.points = round(new_points, 2)
        return round(shift, 2)

    def ranking(self) -> list[tuple[str, float]]:
        scored = []
        for student_id in self.students:
            score = self.final_score(student_id)
            if score is not None:
                scored.append((student_id, score))
        for i in range(len(scored)):
            for j in range(len(scored) - 1 - i):
                a = scored[j]
                b = scored[j + 1]
                if a[1] < b[1] or (a[1] == b[1] and a[0] > b[0]):
                    scored[j] = b
                    scored[j + 1] = a
        return scored

    def at_risk_students(self, threshold: float = 65.0) -> list[str]:
        result = []
        for student_id in self.students:
            score = self.final_score(student_id)
            missing = 0
            for assignment_id in self.assignments:
                if (student_id, assignment_id) not in self.submissions:
                    missing = missing + 1
            if score is None:
                if missing > 0:
                    result.append(student_id)
            elif score < threshold:
                result.append(student_id)
            elif missing >= 3:
                result.append(student_id)
        return sorted(result)

    def student_report(self, student_id: str) -> str:
        if student_id not in self.students:
            raise GradebookError("student is not known: " + str(student_id))
        student = self.students[student_id]
        text = "Report for " + student.name + " (" + student.student_id + ")\n"
        text = text + "Course: " + self.course + "\n"
        text = text + "-" * 44 + "\n"
        for assignment in sorted(self.assignments.values(), key=lambda a: (a.due_day, a.assignment_id)):
            value = self.percentage_for(student_id, assignment.assignment_id)
            if value is None:
                shown = "excused"
            else:
                shown = "%.2f" % value
            title = assignment.title
            if len(title) > 24:
                title = title[:21] + "..."
            text = text + title.ljust(26) + assignment.category.ljust(10) + shown.rjust(8) + "\n"
        text = text + "-" * 44 + "\n"
        for category in CATEGORIES:
            average = self.category_average(student_id, category)
            if average is None:
                shown = "-"
            else:
                shown = "%.2f" % average
            text = text + category.ljust(36) + shown.rjust(8) + "\n"
        score = self.final_score(student_id)
        if score is None:
            text = text + "Final".ljust(36) + "-".rjust(8) + "\n"
        else:
            text = text + "Final".ljust(36) + ("%.2f" % score).rjust(8) + "\n"
        text = text + "Grade".ljust(36) + self.letter_grade(score).rjust(8) + "\n"
        return text

    def class_report(self) -> str:
        text = "Class report: " + self.course + "\n"
        text = text + "-" * 44 + "\n"
        for assignment in sorted(self.assignments.values(), key=lambda a: (a.due_day, a.assignment_id)):
            stats = self.assignment_statistics(assignment.assignment_id)
            title = assignment.title
            if len(title) > 24:
                title = title[:21] + "..."
            if stats["mean"] is None:
                shown = "-"
            else:
                shown = "%.2f" % stats["mean"]
            text = text + title.ljust(26) + str(stats["count"]).rjust(10) + shown.rjust(8) + "\n"
        text = text + "-" * 44 + "\n"
        counts = {}
        for student_id in self.students:
            letter = self.letter_grade(self.final_score(student_id))
            if letter in counts:
                counts[letter] = counts[letter] + 1
            else:
                counts[letter] = 1
        for letter in ("A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D", "F", "I"):
            if letter in counts:
                text = text + ("Grade " + letter).ljust(36) + str(counts[letter]).rjust(8) + "\n"
        return text

    def class_gpa(self) -> float | None:
        total = 0.0
        count = 0
        for student_id in self.students:
            letter = self.letter_grade(self.final_score(student_id))
            if letter == "I":
                continue
            total = total + self.grade_points(letter)
            count = count + 1
        if count == 0:
            return None
        return round(total / count, 2)

    def import_students_csv(self, text: str) -> int:
        if text is None:
            raise GradebookError("text is empty")
        lines = text.strip().splitlines()
        if len(lines) == 0:
            return 0
        header = [part.strip().lower() for part in lines[0].split(",")]
        if header[:3] != ["student_id", "name", "email"]:
            raise GradebookError("header must start with student_id,name,email")
        added = 0
        for number in range(1, len(lines)):
            row = lines[number].strip()
            if row == "":
                continue
            parts = [part.strip() for part in row.split(",")]
            if len(parts) < 3:
                raise GradebookError("line " + str(number + 1) + ": too few fields")
            year = 1
            if len(parts) >= 4 and parts[3] != "":
                try:
                    year = int(parts[3])
                except ValueError:
                    raise GradebookError("line " + str(number + 1) + ": year is not a number")
            self.add_student(parts[0], parts[1], parts[2], year)
            added = added + 1
        return added

    def import_scores_csv(self, text: str) -> int:
        if text is None:
            raise GradebookError("text is empty")
        lines = text.strip().splitlines()
        if len(lines) == 0:
            return 0
        header = [part.strip().lower() for part in lines[0].split(",")]
        if header[:4] != ["student_id", "assignment_id", "points", "day"]:
            raise GradebookError("header must start with student_id,assignment_id,points,day")
        added = 0
        for number in range(1, len(lines)):
            row = lines[number].strip()
            if row == "":
                continue
            parts = [part.strip() for part in row.split(",")]
            if len(parts) < 4:
                raise GradebookError("line " + str(number + 1) + ": too few fields")
            try:
                points = float(parts[2])
                day = int(parts[3])
            except ValueError:
                raise GradebookError("line " + str(number + 1) + ": points or day is not a number")
            excused = len(parts) >= 5 and parts[4].lower() in ("yes", "true", "1")
            self.record_submission(parts[0], parts[1], points, day, excused)
            added = added + 1
        return added

    def export_csv(self) -> str:
        ordered = sorted(self.assignments.values(), key=lambda a: (a.due_day, a.assignment_id))
        header = ["student_id", "name"]
        for assignment in ordered:
            header.append(assignment.assignment_id)
        header.append("final")
        header.append("grade")
        rows = [",".join(header)]
        for student_id in sorted(self.students):
            student = self.students[student_id]
            row = [student_id, student.name]
            for assignment in ordered:
                value = self.percentage_for(student_id, assignment.assignment_id)
                if value is None:
                    row.append("EX")
                else:
                    row.append("%.2f" % value)
            score = self.final_score(student_id)
            if score is None:
                row.append("")
            else:
                row.append("%.2f" % score)
            row.append(self.letter_grade(score))
            rows.append(",".join(row))
        return "\n".join(rows) + "\n"
