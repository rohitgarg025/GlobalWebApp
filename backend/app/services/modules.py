"""Module ids shared between role definitions and API guards.

These string ids are mirrored in the Flutter app's navigation.
"""

MODULE_REPORT_TRANSFORMER = "report_transformer"
MODULE_QUANTITY_SHEET = "quantity_sheet"
MODULE_PROJECT_SCHEDULE = "project_schedule"
MODULE_HINDRANCE_REGISTER = "hindrance_register"
MODULE_USER_MANAGEMENT = "user_management"
MODULE_QUANTITY_TAKEOFF = "quantity_takeoff"
MODULE_BBS = "bbs"
# Permission (not a screen): may approve a BBS run. Admins have every module.
MODULE_BBS_APPROVE = "bbs_approve"
MODULE_DRAWING_REGISTER = "drawing_register"
# Permission (not a screen): may delete drawings and revisions in the register.
MODULE_DRAWING_REGISTER_DELETE = "drawing_register_delete"

ALL_MODULES = [
    MODULE_REPORT_TRANSFORMER,
    MODULE_QUANTITY_SHEET,
    MODULE_PROJECT_SCHEDULE,
    MODULE_HINDRANCE_REGISTER,
    MODULE_QUANTITY_TAKEOFF,
    MODULE_BBS,
    MODULE_BBS_APPROVE,
    MODULE_DRAWING_REGISTER,
    MODULE_DRAWING_REGISTER_DELETE,
    MODULE_USER_MANAGEMENT,
]
