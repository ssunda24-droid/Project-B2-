"""Auto-graded task runner (Project B2). See docs/30-task-spec.md sections 3-5."""

from t2harness.taskrunner.grader import grade_task
from t2harness.taskrunner.tasks import Task, load_inputs, load_task, load_tasks, render_instruction

__all__ = ["Task", "grade_task", "load_inputs", "load_task", "load_tasks", "render_instruction"]
