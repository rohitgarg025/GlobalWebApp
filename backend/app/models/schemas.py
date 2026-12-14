from pydantic import BaseModel
from typing import List, Optional


class ReportTypeInfo(BaseModel):
    id: str
    display_name: str
    description: str
    required_files_count: int  # -1 means variable (multiple of 3)
    input_file_labels: List[str]
    supports_multiple_projects: bool = False
    files_per_project: Optional[int] = None
    # The user also picks a month (YYYY-MM) and confirms the exports are as of its end.
    requires_month: bool = False
    # The user also picks the app project; its schedule, hindrances and earlier reports are used.
    requires_project: bool = False


class ReportTypesResponse(BaseModel):
    report_types: List[ReportTypeInfo]


class OutputFile(BaseModel):
    file_id: str
    filename: str
    download_url: str
    size_bytes: int
    report_label: str


class GenerateReportResponse(BaseModel):
    job_id: str
    status: str
    output_files: List[OutputFile]
    # Problems that didn't stop the report but the user should know about.
    warnings: List[str] = []


class HealthResponse(BaseModel):
    status: str
    version: str


class GoogleLoginRequest(BaseModel):
    id_token: str


class ProjectAccessOut(BaseModel):
    id: int
    name: str
    role: str  # owner | admin | editor | viewer


class AuthUserOut(BaseModel):
    id: int
    email: str
    name: Optional[str] = None
    picture: Optional[str] = None
    role: str
    # True while the email is in ADMIN_EMAILS: the user is always admin and the role can't be changed
    admin_locked: bool = False
    modules: List[str]
    last_login_at: Optional[str] = None
    # [{id, name, role}]: the projects the user may open, with their project role
    projects: Optional[List[ProjectAccessOut]] = None


class LoginResponse(BaseModel):
    token: str
    user: AuthUserOut


class RoleOut(BaseModel):
    id: int
    name: str
    modules: List[str]
    is_system: bool


class RoleCreateRequest(BaseModel):
    name: str
    modules: List[str]


class RoleUpdateRequest(BaseModel):
    name: Optional[str] = None
    modules: Optional[List[str]] = None


class AssignRoleRequest(BaseModel):
    role_id: int
