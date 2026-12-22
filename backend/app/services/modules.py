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
MODULE_CONTRACT_EXTRACTOR = "contract_extractor"
MODULE_DRAWING_REGISTER = "drawing_register"
MODULE_QUARTERLY_PLAN = "quarterly_plan"
# Permission (not a screen): sees every project (at least as a viewer), like the admin role does.
MODULE_ALL_PROJECTS = "all_projects"
# Permission (not a screen): may change the Quarterly Plan achievement colour bands for everyone.
MODULE_QUARTERLY_PLAN_BANDS = "quarterly_plan_bands"
MODULE_VOICE_AGENT = "voice_agent"
# Permission (not a screen): may delete drawings and revisions in the register.
MODULE_DRAWING_REGISTER_DELETE = "drawing_register_delete"

ALL_MODULES = [
    MODULE_REPORT_TRANSFORMER,
    MODULE_QUANTITY_SHEET,
    MODULE_PROJECT_SCHEDULE,
    MODULE_HINDRANCE_REGISTER,
    MODULE_QUANTITY_TAKEOFF,
    MODULE_BBS,
    MODULE_CONTRACT_EXTRACTOR,
    MODULE_DRAWING_REGISTER,
    MODULE_DRAWING_REGISTER_DELETE,
    MODULE_ALL_PROJECTS,
    MODULE_QUARTERLY_PLAN,
    MODULE_QUARTERLY_PLAN_BANDS,
    MODULE_VOICE_AGENT,
    MODULE_USER_MANAGEMENT,
]
