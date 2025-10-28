from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timezone

db = SQLAlchemy()

class User(UserMixin, db.Model):
    """User model for authentication."""
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200))
    role = db.Column(db.String(80), nullable=False, default='Employee')
    employee = db.relationship('Employee', backref='user', uselist=False, cascade="all, delete-orphan")

    # *** ADDED: Relationship to QueryReply ***
    query_replies = db.relationship('QueryReply', backref='author', lazy=True)

    # *** ADDED: Relationship to Notification ***
    notifications = db.relationship('Notification', backref='user', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f'<User {self.username}>'

class Employee(db.Model):
    """Employee profile information with all required fields."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    
    # --- All fields from your new employee module ---
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False, default='')
    employee_id_str = db.Column(db.String(50), unique=True, nullable=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    dob = db.Column(db.Date, nullable=True)
    gender = db.Column(db.String(20), nullable=True)
    marital_status = db.Column(db.String(20), nullable=True)
    department = db.Column(db.String(100), nullable=True)
    designation = db.Column(db.String(100), nullable=True)
    salary = db.Column(db.Float, nullable=True)
    joining_date = db.Column(db.Date, nullable=True)
    resume_file = db.Column(db.String(100), nullable=True)
    image_file = db.Column(db.String(100), nullable=False, default='default.jpg')

    # Relationships
    # *** MODIFIED: Changed lazy=True to lazy='dynamic' to enable .filter_by() ***
    attendance_records = db.relationship('Attendance', backref='employee', lazy='dynamic', cascade="all, delete-orphan")
    leave_requests = db.relationship('LeaveRequest', backref='employee', lazy=True, cascade="all, delete-orphan")

    # *** ADDED: Relationship to Query ***
    queries = db.relationship('Query', backref='employee', lazy=True, cascade="all, delete-orphan")

    # *** ADDED: Relationship to WorkEntry ***
    work_entries = db.relationship('WorkEntry', backref='employee', lazy=True, cascade="all, delete-orphan")

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __repr__(self):
        return f'<Employee {self.full_name}>'

# --- *** MODIFIED ATTENDANCE MODEL *** ---
class Attendance(db.Model):
    """Attendance records for employees, based on automatic check-in/out."""
    id = db.Column(db.Integer, primary_key=True)
    
    # Foreign Key to link to the Employee profile
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    
    date = db.Column(db.Date, nullable=False, default=lambda: datetime.now(timezone.utc).date())
    check_in_time = db.Column(db.DateTime, nullable=False, default=datetime.now(timezone.utc))
    check_out_time = db.Column(db.DateTime, nullable=True)
    total_hours = db.Column(db.Float, nullable=True) # Stored in hours

    def __repr__(self):
        return f'<Attendance for {self.employee_id} on {self.date}>'
# --- *** END OF MODIFICATION *** ---


class LeaveRequest(db.Model):
    """Leave requests submitted by employees."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(50), default='Pending')
    created_at = db.Column(db.DateTime, default=datetime.now(timezone.utc))

    def __repr__(self):
        return f'<LeaveRequest by {self.employee_id} ({self.status})>'


# --- *** NEW MODELS FOR QUERIES FEATURE *** ---

class Query(db.Model):
    """Represents a single query thread/ticket."""
    id = db.Column(db.Integer, primary_key=True)
    subject = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(50), nullable=False, default='Open') # e.g., Open, In Progress, Closed
    created_at = db.Column(db.DateTime, default=datetime.now(timezone.utc))
    
    # Foreign Key to link to the employee who started it
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    
    # This links to all the replies in this thread
    replies = db.relationship('QueryReply', backref='parent_query', lazy=True, cascade="all, delete-orphan", order_by='QueryReply.created_at')

    def __repr__(self):
        return f'<Query {self.id}: {self.subject}>'

class QueryReply(db.Model):
    """Represents a single message within a query thread."""
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now(timezone.utc))

    # Foreign Key to link to the main query thread
    query_id = db.Column(db.Integer, db.ForeignKey('query.id'), nullable=False)

    # Foreign Key to link to the user (Employee or Admin) who sent the message
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    def __repr__(self):
        return f'<QueryReply {self.id} for Query {self.query_id}>'


class Holiday(db.Model):
    """Company holidays."""
    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, nullable=False, unique=True)
    description = db.Column(db.String(255), nullable=True)

    def __repr__(self):
        return f'<Holiday {self.date}>'

class Activity(db.Model):
    """Activity log for daily activities."""
    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(50), nullable=False)  # e.g., 'password_change', 'attendance', 'query'
    text = db.Column(db.Text, nullable=False)
    time = db.Column(db.DateTime, default=datetime.now(timezone.utc))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)  # Optional, for user-specific activities

    def __repr__(self):
        return f'<Activity {self.id}: {self.type} - {self.text[:50]}...>'

class Notification(db.Model):
    """Notifications for admin alerts."""
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    query_id = db.Column(db.Integer, db.ForeignKey('query.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now(timezone.utc))
    is_read = db.Column(db.Boolean, default=False)

    def __repr__(self):
        return f'<Notification {self.id}: {self.message[:50]}...>'

class WorkEntry(db.Model):
    """Daily work entries for employees."""
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    date = db.Column(db.Date, nullable=False, default=lambda: datetime.now(timezone.utc).date())
    work_description = db.Column(db.Text, nullable=False)

    def __repr__(self):
        return f'<WorkEntry for {self.employee_id} on {self.date}>'