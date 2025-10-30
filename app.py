import os
import calendar
import pandas as pd
import io # For in-memory file handling
from flask import Flask, render_template, redirect, url_for, flash, request, send_file, jsonify
from flask_login import LoginManager, login_user, logout_user, current_user, login_required
# --- Make sure models are imported correctly ---
from models import db, User, Employee, Attendance, LeaveRequest, Query, QueryReply, Holiday, Notification, Activity, WorkEntry
from datetime import datetime, date, timedelta, time # Ensure timedelta/time are imported
from dateutil.relativedelta import relativedelta # *** ADDED for date calculations ***
from werkzeug.utils import secure_filename
from sqlalchemy import extract
from flask_migrate import Migrate # *** ADDED Flask-Migrate import ***
import pytz # *** ADDED pytz ***
from datetime import timezone # *** ENSURED timezone import ***
from markupsafe import Markup # *** FIX: ADDED Markup import for nl2br filter ***


basedir = os.path.abspath(os.path.dirname(__file__))

# --- APP CONFIGURATION ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'a-very-secret-and-secure-key'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(basedir, 'instance', 'hrms.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join(basedir, 'static/profile_pics')

# Ensure upload folder exists
if not os.path.exists(app.config['UPLOAD_FOLDER']):
    os.makedirs(app.config['UPLOAD_FOLDER'])

# --- INITIALIZE EXTENSIONS ---
db.init_app(app)
migrate = Migrate(app, db)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# --- REGISTER CUSTOM TEMPLATE FILTERS ---
@app.template_filter('nl2br')
def nl2br(s):
    """Converts newlines to <br/> tags for display in HTML."""
    if s is None:
        return s
    # Use Markup to safely inject HTML breaks
    return Markup(s.replace('\n', '<br>'))
# --- END FIX ---

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))

@app.context_processor
def inject_current_date():
    return {'current_date': date.today(), 'datetime': datetime}

# --- DATABASE SETUP COMMAND ---
@app.cli.command("init-db")
def init_db_command():
    with app.app_context():
        db.create_all()
        # Add default admin if not exists
        if not User.query.filter_by(username='admin@hrms.com').first():
            admin_user = User(username='admin@hrms.com', role='Admin')
            admin_user.set_password('admin123')
            # Check if associated employee exists before creating
            if not Employee.query.filter_by(email='admin@hrms.com').first():
                 admin_employee = Employee(user=admin_user, first_name='Admin', last_name='Istrator', email='admin@hrms.com', department='IT', designation='System Admin', employee_id_str='ADMIN001', salary=0) # Added default salary
                 db.session.add(admin_employee) # Add employee only if user is added
            db.session.add(admin_user)
            print("Created Admin user (admin@hrms.com/admin123).")
        # Add default employee if not exists
        if not User.query.filter_by(username='john.doe@hrms.com').first():
            emp_user = User(username='john.doe@hrms.com', role='Employee')
            emp_user.set_password('john123')
            if not Employee.query.filter_by(email='john.doe@hrms.com').first():
                 john_employee = Employee(user=emp_user, first_name='John', last_name='Doe', email='john.doe@hrms.com', department='Sales', designation='Sales Representative', employee_id_str='EMP001', salary=50000) # Added employee_id_str and salary
                 db.session.add(john_employee)
            db.session.add(emp_user)
            print("Created Employee user (john.doe@hrms.com/john123).")

        try:
            db.session.commit()
            print('Database initialized and default users created.')
        except Exception as e:
            db.session.rollback()
            print(f"Error initializing DB: {e}")


# --- AUTHENTICATION ROUTES ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        role = request.form.get('role')  # Log the role as well
        work_description = request.form.get('work_description')
        print(f"DEBUG: Login attempt - Username: {username}, Role: {role}")
        user = User.query.filter_by(username=username).first()
        if user:
            print(f"DEBUG: User found - ID: {user.id}, Role: {user.role}, Password check: {user.check_password(password)}")
            if user.check_password(password):
                login_user(user)
                # Handle work entry for employees and admins
                if user.employee and work_description:
                    today = date.today()
                    # Check if work entry already exists for today
                    existing_entry = WorkEntry.query.filter_by(employee_id=user.employee.id, date=today).first()
                    if existing_entry:
                        # Update existing entry
                        existing_entry.work_description = work_description
                        db.session.commit()
                    else:
                        # Create new entry
                        new_entry = WorkEntry(employee_id=user.employee.id, work_description=work_description)
                        db.session.add(new_entry)
                        db.session.commit()

                # Create notification for admin about user login
                if user.role != 'Admin':
                    admin_users = User.query.filter_by(role='Admin').all()
                    for admin in admin_users:
                        notification = Notification(
                            message=f"User {user.username} logged in at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                            user_id=admin.id
                        )
                        db.session.add(notification)
                    db.session.commit()

                next_page = request.args.get('next')
                print(f"DEBUG: Login successful for user {username}")
                return redirect(next_page or url_for('dashboard'))
            else:
                print(f"DEBUG: Password incorrect for user {username}")
        else:
            print(f"DEBUG: User not found for username {username}")
        flash('Invalid username or password.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    # Logout notification removed as per user request

    logout_user()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))


# --- *** NEW ABSENCE MARKING FUNCTION *** ---
def mark_absent_if_missed():
    """
    Checks all employees for absence on the most recent completed workday
    and marks them 'Absent' (by creating a 0-hour record) if no check-in
    or approved leave record exists for that day.
    """
    today = date.today()
    # Find the most recent COMPLETE workday (yesterday, generally)
    last_workday = today - timedelta(days=1)

    # We only care about employees, excluding admin
    all_employees = Employee.query.filter(Employee.email != 'admin@hrms.com').all()

    records_to_commit = []

    for employee in all_employees:
        # 1. Check if an attendance record already exists for the last workday
        attendance_record = Attendance.query.filter_by(
            employee_id=employee.id,
            date=last_workday
        ).first()

        # 2. Check if an APPROVED leave request covers the last workday
        leave_record = LeaveRequest.query.filter(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == 'Approved',
            LeaveRequest.start_date <= last_workday,
            LeaveRequest.end_date >= last_workday
        ).first()

        # If NO attendance record exists AND they weren't on approved leave
        # AND today is AFTER the last workday (prevents marking future days)
        if not attendance_record and not leave_record and today > last_workday:

            # Create an entry with 0 hours, which counts as an 'Absent' entry
            new_absence = Attendance(
                employee_id=employee.id,
                date=last_workday,
                check_in_time=datetime.combine(last_workday, time(0, 0, tzinfo=timezone.utc)),
                check_out_time=datetime.combine(last_workday, time(0, 0, tzinfo=timezone.utc)),
                total_hours=0.0
            )
            records_to_commit.append(new_absence)

    if records_to_commit:
        db.session.add_all(records_to_commit)
        db.session.commit()
# --- *** END ABSENCE MARKING FUNCTION *** ---


# --- CORE APPLICATION ROUTES ---
@app.route('/')
@app.route('/dashboard')
@login_required
def dashboard():
    today = date.today()

    # *** ADDED: Run the absence check before fetching any data ***
    mark_absent_if_missed()
    # *** END ADDITION ***

    if current_user.role in ['Admin', 'HR']:
        employee_count = Employee.query.count()

        selected_date_str = request.args.get('selected_date', today.strftime('%Y-%m-%d'))
        try:
            selected_date = datetime.strptime(selected_date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            selected_date = today
            selected_date_str = today.strftime('%Y-%m-%d')

        # --- *** CORRECTED: Count based on automatic Attendance model *** ---
        attendance_count = Attendance.query.filter(
            Attendance.date == selected_date
        ).count()
        # --- *** END CORRECTION *** ---

        leave_pending = LeaveRequest.query.filter_by(status='Pending').count()
        active_projects = 0 # Placeholder

        # --- *** NEW: Fetch daily activities for selected date *** ---
        # Get check-in/check-out activities
        attendance_activities = Attendance.query.filter(
            Attendance.date == selected_date
        ).join(Employee).order_by(Attendance.check_in_time).all()

        # Get query submissions for the selected date
        query_activities = Query.query.filter(
            Query.created_at.cast(db.Date) == selected_date
        ).join(Employee).order_by(Query.created_at).all()

        # Get password change activities for the selected date
        password_change_activities = Activity.query.filter(
            Activity.type == 'password_change',
            Activity.time.cast(db.Date) == selected_date
        ).order_by(Activity.time).all()

        # Get work entries for the selected date
        work_activities = WorkEntry.query.filter(
            WorkEntry.date == selected_date
        ).join(Employee).order_by(WorkEntry.date).all()

        # Combine and sort activities by time
        recent_activities = []

        # Add attendance activities
        for att in attendance_activities:
            ist_tz = pytz.timezone('Asia/Kolkata')
            check_in_time = None
            check_out_time = None

            if att.check_in_time:
                utc_check_in = att.check_in_time.replace(tzinfo=timezone.utc)
                check_in_time = utc_check_in.astimezone(ist_tz)

            if att.check_out_time:
                utc_check_out = att.check_out_time.replace(tzinfo=timezone.utc)
                check_out_time = utc_check_out.astimezone(ist_tz)

            activity_text = f"{att.employee.full_name} checked in"
            if check_in_time:
                activity_text += f" at {check_in_time.strftime('%I:%M %p')}"
            if check_out_time:
                activity_text += f" and checked out at {check_out_time.strftime('%I:%M %p')}"

            recent_activities.append({
                'type': 'attendance',
                'text': activity_text,
                'time': check_in_time or check_out_time,
                'icon': 'fas fa-clock'
            })

        # Add query activities
        for query in query_activities:
            ist_tz = pytz.timezone('Asia/Kolkata')
            utc_created = query.created_at.replace(tzinfo=timezone.utc)
            ist_created = utc_created.astimezone(ist_tz)

            recent_activities.append({
                'type': 'query',
                'text': f"{query.employee.full_name} submitted query: {query.subject}",
                'time': ist_created,
                'icon': 'fas fa-comments'
            })

        # Add password change activities
        for activity in password_change_activities:
            ist_tz = pytz.timezone('Asia/Kolkata')
            utc_created = activity.time.replace(tzinfo=timezone.utc)
            ist_created = utc_created.astimezone(ist_tz)

            recent_activities.append({
                'type': 'password_change',
                'text': activity.text,
                'time': ist_created,
                'icon': 'fas fa-key'
            })

        # Add work entry activities
        for work_entry in work_activities:
            recent_activities.append({
                'type': 'work',
                'text': f"{work_entry.employee.full_name} logged work: {work_entry.work_description}",
                'time': None,  # Work entries don't have timestamps, so we'll sort them differently
                'icon': 'fas fa-briefcase'
            })

        # Filter out activities with None time and sort by time (most recent first)
        recent_activities = [activity for activity in recent_activities if activity.get('time') is not None]
        recent_activities.sort(key=lambda x: x['time'], reverse=True)
        # --- *** END NEW ACTIVITIES FETCH *** ---

        return render_template('dashboard.html',
                                  employee_count=employee_count,
                                  attendance_count=attendance_count,
                                  leave_pending=leave_pending,
                                  active_projects=active_projects,
                                  recent_activities=recent_activities,
                                  selected_date=selected_date,
                                  selected_date_str=selected_date_str,
                                  today=today
                                )
    else: # Employee View
        employee = current_user.employee
        if not employee:
            flash('Employee record not found for this user. Please contact admin.', 'danger')
            logout_user()
            return redirect(url_for('login'))

        my_pending_leaves = LeaveRequest.query.filter_by(employee_id=employee.id, status='Pending').count()
        my_approved_leaves = LeaveRequest.query.filter_by(employee_id=employee.id, status='Approved').count()
        my_projects = 0 # Placeholder
        return render_template('dashboard.html',
                                 my_pending_leaves=my_pending_leaves,
                                 my_approved_leaves=my_approved_leaves,
                                 my_projects=my_projects,
                                 recent_activities=[])


# --- EMPLOYEE MANAGEMENT ROUTES ---
@app.route('/employees')
@login_required
def employee_management():
    if current_user.role not in ['Admin', 'HR']:
        flash('You do not have permission to access this page.', 'danger')
        return redirect(url_for('dashboard'))
    all_employees = Employee.query.order_by(Employee.first_name).all()
    return render_template('employees.html', employees=all_employees, action='list', title='Manage Employees')

@app.route('/employees/add', methods=['GET', 'POST'])
@login_required
def add_employee():
    if current_user.role not in ['Admin', 'HR']:
        flash('You do not have permission for this action.', 'danger')
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        email = request.form.get('email')
        if not email:
             flash('Email is required.', 'danger')
             return render_template('employees.html', action='add', title='Add New Employee')

        if User.query.filter_by(username=email).first() or Employee.query.filter_by(email=email).first():
            flash('A user or employee with that email already exists.', 'danger')
            return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)

        password = request.form.get('password')
        if not password:
             flash('Password is required.', 'danger')
             return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)

        image_filename = 'default.jpg'
        if 'image' in request.files:
            file = request.files['image']
            if file.filename != '':
                if file:
                    image_filename = secure_filename(file.filename)
                    try:
                        file.save(os.path.join(app.config['UPLOAD_FOLDER'], image_filename))
                    except Exception as e:
                         flash(f'Error saving image: {e}', 'danger')
                         return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)
                else:
                     flash('Invalid image file submitted.', 'danger')
                     return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)

        new_user = User(username=email, role='Employee')
        new_user.set_password(password)

        try:
            dob_date = datetime.strptime(request.form['dob'], '%Y-%m-%d').date() if request.form.get('dob') else None
            joining_date_str = request.form.get('joining_date')
            joining_date = datetime.strptime(joining_date_str, '%Y-%m-%d').date() if joining_date_str else None
            salary_str = request.form.get('salary', '0').strip()
            salary_val = float(salary_str) if salary_str else 0.0

            new_employee = Employee(
                user=new_user,
                first_name=request.form['first_name'],
                last_name=request.form['last_name'],
                email=email,
                dob=dob_date,
                joining_date=joining_date,
                gender=request.form['gender'],
                marital_status=request.form['marital_status'],
                department=request.form['department'],
                designation=request.form['designation'],
                salary=salary_val,
                employee_id_str=request.form.get('employee_id_str'),
                image_file=image_filename
            )

            # Handle resume upload
            if 'resume' in request.files:
                resume_file = request.files['resume']
                if resume_file.filename != '':
                    if resume_file:
                        resume_filename = secure_filename(resume_file.filename)
                        try:
                            resume_file.save(os.path.join(app.config['UPLOAD_FOLDER'], resume_filename))
                            new_employee.resume_file = resume_filename
                        except Exception as e:
                            flash(f'Error saving resume: {e}', 'danger')
                            return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)

            db.session.add(new_user)
            db.session.add(new_employee)
            db.session.commit()
            flash(f"Employee '{new_employee.full_name}' added successfully!", 'success')
            return redirect(url_for('employee_management'))

        except ValueError as ve:
             flash(f'Invalid data: {ve}. Check date or salary format.', 'danger')
             db.session.rollback()
             return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)
        except Exception as e:
             flash(f'An error occurred: {e}', 'danger')
             db.session.rollback()
             return render_template('employees.html', action='add', title='Add New Employee', form_data=request.form)

    # GET request
    return render_template('employees.html', action='add', title='Add New Employee')


@app.route('/employees/view/<int:employee_id>')
@login_required
def view_employee(employee_id):
    employee = db.session.get(Employee, employee_id)
    if not employee:
         flash('Employee not found.', 'danger')
         return redirect(url_for('employee_management'))

    # Allow users to view their own profile, Admins/HR can view anyone
    if employee.user_id != current_user.id and current_user.role not in ['Admin', 'HR']:
        flash('Permission denied.', 'danger')
        return redirect(url_for('dashboard'))

    return render_template('employees.html', employee=employee, action='view', title='Employee Details')


@app.route('/employees/edit/<int:employee_id>', methods=['GET', 'POST'])
@login_required
def edit_employee(employee_id):
    if current_user.role not in ['Admin', 'HR']:
        flash('You do not have permission for this action.', 'danger')
        return redirect(url_for('dashboard'))

    employee = db.session.get(Employee, employee_id)
    if not employee:
        flash('Employee not found.', 'danger')
        return redirect(url_for('employee_management'))

    if request.method == 'POST':
        try:
            employee.first_name = request.form.get('first_name', employee.first_name)
            employee.last_name = request.form.get('last_name', employee.last_name)

            new_email = request.form.get('email')
            if new_email and new_email != employee.email:
                existing_user = User.query.filter(User.username == new_email, User.id != employee.user_id).first()
                existing_employee = Employee.query.filter(Employee.email == new_email, Employee.id != employee.id).first()
                if existing_user or existing_employee:
                    flash('That email is already in use by another account.', 'danger')
                    return render_template('employees.html', action='edit', employee=employee, title='Edit Employee')

                employee.email = new_email
                if employee.user:
                    employee.user.username = new_email

            dob_str = request.form.get('dob')
            employee.dob = datetime.strptime(dob_str, '%Y-%m-%d').date() if dob_str else employee.dob
            joining_date_str = request.form.get('joining_date')
            employee.joining_date = datetime.strptime(joining_date_str, '%Y-%m-%d').date() if joining_date_str else employee.joining_date
            employee.gender = request.form.get('gender', employee.gender)
            employee.marital_status = request.form.get('marital_status', employee.marital_status)
            employee.department = request.form.get('department', employee.department)
            employee.designation = request.form.get('designation', employee.designation)
            salary_str = request.form.get('salary', '').strip()
            employee.salary = float(salary_str) if salary_str else employee.salary
            employee.employee_id_str = request.form.get('employee_id_str', employee.employee_id_str)

            # --- Password Update Logic ---
            new_password = request.form.get('new_password')
            if new_password:
                if employee.user:
                    employee.user.set_password(new_password)
                    flash('Password updated successfully.', 'info')
                else:
                    flash('Cannot update password: No associated user account found.', 'warning')
            # --- End Password Update Logic ---

            if 'image' in request.files:
                file = request.files['image']
                if file.filename != '':
                    if file:
                        image_filename = secure_filename(file.filename)
                        file.save(os.path.join(app.config['UPLOAD_FOLDER'], image_filename))
                        employee.image_file = image_filename
                    else:
                         flash('Invalid image file submitted during update.', 'warning')

            if 'resume' in request.files:
                resume_file = request.files['resume']
                if resume_file.filename != '':
                    if resume_file:
                        resume_filename = secure_filename(resume_file.filename)
                        try:
                            resume_file.save(os.path.join(app.config['UPLOAD_FOLDER'], resume_filename))
                            employee.resume_file = resume_filename
                        except Exception as e:
                            flash(f'Error saving resume: {e}', 'warning')
                    else:
                          flash('Invalid resume file submitted during update.', 'warning')

            db.session.commit()
            flash(f"Employee '{employee.full_name}' updated successfully!", 'success')
            return redirect(url_for('employee_management'))

        except ValueError as ve:
             flash(f'Invalid data format during update: {ve}. Check date or salary.', 'danger')
             db.session.rollback()
             return render_template('employees.html', action='edit', employee=employee, title='Edit Employee')
        except Exception as e:
             flash(f'An error occurred during update: {e}', 'danger')
             db.session.rollback()
             return render_template('employees.html', action='edit', employee=employee, title='Edit Employee')

    # GET request
    return render_template('employees.html', action='edit', employee=employee, title='Edit Employee')


@app.route('/employees/delete/<int:employee_id>', methods=['POST'])
@login_required
def delete_employee(employee_id):
    if current_user.role not in ['Admin', 'HR']:
        flash('You do not have permission for this action.', 'danger')
        return redirect(url_for('dashboard'))

    employee = db.session.get(Employee, employee_id)
    if not employee:
        flash('Employee not found.', 'danger')
        return redirect(url_for('employee_management'))

    if employee.user and employee.user.username == 'admin@hrms.com':
         flash('Cannot delete the primary admin account.', 'danger')
         return redirect(url_for('employee_management'))

    try:
        user = employee.user
        # --- CORRECTED: Delete dependent records based on automatic Attendance model ---
        Attendance.query.filter_by(employee_id=employee.id).delete()
        # --- END CORRECTION ---
        LeaveRequest.query.filter_by(employee_id=employee.id).delete()

        # Deleting Queries and Replies
        queries = Query.query.filter_by(employee_id=employee.id).all()
        for q in queries:
            QueryReply.query.filter(QueryReply.query_id == q.id).delete()
            db.session.delete(q)

        db.session.delete(employee)
        if user:
            # Also delete replies from the user account itself
            QueryReply.query.filter_by(user_id=user.id).delete()
            db.session.delete(user)

        db.session.commit()
        flash(f"Employee '{employee.full_name}' and associated records/account deleted.", 'success')
    except Exception as e:
        db.session.rollback()
        flash(f"An error occurred while deleting the employee: {e}", 'danger')

    return redirect(url_for('employee_management'))


@app.route('/employees/salary/<int:employee_id>')
@login_required
def salary_details(employee_id):
    if current_user.role not in ['Admin', 'HR']:
        flash('You do not have permission to access this page.', 'danger')
        return redirect(url_for('dashboard'))

    employee = db.session.get(Employee, employee_id)
    if not employee:
        flash('Employee not found.', 'danger')
        return redirect(url_for('employee_management'))

    payroll_history = [] # Placeholder
    current_month_status = "Pending" # Placeholder

    return render_template('salary_details.html',
                           employee=employee,
                           payroll_history=payroll_history,
                           current_month_status=current_month_status,
                           title=f"Salary for {employee.full_name}")


# --- *** BEGIN NEW AUTOMATIC ATTENDANCE ROUTES *** ---

# --- HELPER FUNCTION: For month navigation ---
def get_calendar_data(year, month):
    """Generates calendar weeks and month name."""
    cal = calendar.Calendar(firstweekday=calendar.SUNDAY)
    calendar_weeks = cal.monthdayscalendar(year, month)
    month_name = datetime(year, month, 1).strftime('%B')

    current_date = date(year, month, 1)
    prev_month = current_date - relativedelta(months=1)
    next_month = current_date + relativedelta(months=1)

    prev_month_url = url_for('attendance', year=prev_month.year, month=prev_month.month)
    next_month_url = url_for('attendance', year=next_month.year, month=next_month.month)

    return {
        "calendar_weeks": calendar_weeks,
        "month_name": month_name,
        "view_year": year,
        "view_month": month,
        "prev_month_url": prev_month_url,
        "next_month_url": next_month_url
    }

# --- *** MODIFIED HELPER FUNCTION: With Timezone Conversion (IST) *** ---
def get_employee_check_in_status(employee_id):
    """Helper function to check user's status for today, converting UTC to IST."""
    today = date.today()
    record = Attendance.query.filter_by(employee_id=employee_id, date=today).first()

    # Define your target timezone (IST)
    local_tz = pytz.timezone('Asia/Kolkata')

    if not record:
        return 'None', 'Please check in to mark your attendance.'

    # Convert Check-In Time
    if record.check_in_time:
        # Make UTC time aware, then convert to local
        utc_check_in = record.check_in_time.replace(tzinfo=timezone.utc)
        local_check_in = utc_check_in.astimezone(local_tz)
        check_in_str = local_check_in.strftime("%I:%M %p %Z") # e.g., 04:35 PM IST
    else:
        check_in_str = "N/A"

    # Convert Check-Out Time (if it exists)
    if record.check_out_time:
        utc_check_out = record.check_out_time.replace(tzinfo=timezone.utc)
        local_check_out = utc_check_out.astimezone(local_tz)
        check_out_str = local_check_out.strftime("%I:%M %p %Z") # e.g., 04:36 PM IST
        return 'Checked Out', f'Checked out at {check_out_str}' # Return converted time
    else:
         # Still checked in
        return 'Checked In', f'Checked in at {check_in_str}' # Return converted time

    return 'None', 'Please check in to mark your attendance.'
# --- *** END MODIFICATION *** ---


# --- MAIN ATTENDANCE ROUTE (Handles GET only) ---
@app.route('/attendance', defaults={'year': None, 'month': None}, methods=['GET'])
@app.route('/attendance/<int:year>/<int:month>', methods=['GET'])
@login_required
def attendance(year, month):
    today = date.today()
    if year is None: year = today.year
    if month is None: month = today.month

    # Validate month and year range
    try:
        if not (1 <= month <= 12): month = today.month
        if not (1900 < year < 2200): year = today.year
        viewing_date = date(year, month, 1) # Check if date is valid
    except ValueError:
        flash('Invalid year or month specified.', 'warning')
        year = today.year
        month = today.month

    calendar_data = get_calendar_data(year, month)
    num_days_in_month = calendar.monthrange(year, month)[1]

    # *** ADDED: Run the absence check before fetching any data ***
    mark_absent_if_missed()
    # *** END ADDITION ***

    # Fetch holidays for the viewed month
    holiday_dates = {h.date.day for h in Holiday.query.filter(
        extract('year', Holiday.date) == year,
        extract('month', Holiday.date) == month
    ).all()}

    # Define IST timezone for display of check-in/out times in the calendar
    local_tz = pytz.timezone('Asia/Kolkata')

    if current_user.role == 'Employee':
        # --- EMPLOYEE VIEW LOGIC ---
        employee = current_user.employee
        if not employee:
             flash('Employee record not found.', 'danger')
             return redirect(url_for('dashboard'))

        # 1. Get check-in status for today's buttons (Uses IST)
        status, message = get_employee_check_in_status(employee.id)

        # 2. Get attendance records for the calendar
        records = Attendance.query.filter(
            Attendance.employee_id == employee.id,
            extract('year', Attendance.date) == year,
            extract('month', Attendance.date) == month
        ).all()

        # 3. Get leave records for the calendar
        leaves = LeaveRequest.query.filter(
            LeaveRequest.employee_id == employee.id,
            LeaveRequest.status == 'Approved',
            LeaveRequest.start_date <= date(year, month, calendar.monthrange(year, month)[1]),
            LeaveRequest.end_date >= date(year, month, 1)
        ).all()

        # Create the status map and time details map for the template
        monthly_status_map = {}
        daily_time_details = {} 

        for rec in records:
            # Check-in record marks them as 'Present'
            monthly_status_map[rec.date.day] = 'Present'

            # Convert and store times in IST
            check_in = rec.check_in_time.replace(tzinfo=timezone.utc).astimezone(local_tz).strftime("%I:%M %p")
            check_out = ""
            if rec.check_out_time:
                 check_out = rec.check_out_time.replace(tzinfo=timezone.utc).astimezone(local_tz).strftime("%I:%M %p")

            daily_time_details[rec.date.day] = {
                'check_in': check_in,
                'check_out': check_out
            }


        for leave in leaves:
            day_iterator = leave.start_date
            while day_iterator <= leave.end_date:
                if day_iterator.year == year and day_iterator.month == month:
                    # Approved leave overrides 'Present'
                    monthly_status_map[day_iterator.day] = 'Leave'
                    daily_time_details[day_iterator.day] = {'check_in': 'L', 'check_out': 'EAVE'} # Clear time on leave day
                day_iterator += timedelta(days=1)

        return render_template(
            'attendance.html',
            current_date=today,
            check_in_status=status,
            status_message=message, # This now contains IST time
            monthly_status_map=monthly_status_map,
            daily_time_details=daily_time_details, # *** PASS NEW TIME DATA ***
            holiday_dates=holiday_dates,
            **calendar_data
        )

    else:
        # --- ADMIN/HR VIEW LOGIC ---

        # 1. Get data for the Stats Cards
        employee_count = Employee.query.count()
        leave_pending = LeaveRequest.query.filter_by(status='Pending').count()
        active_projects = 0 # Placeholder
        attendance_count = Attendance.query.filter(Attendance.date == today).count()

        # 2. Get all employees
        all_employees = Employee.query.order_by(Employee.first_name).all()

        # 3. Get all attendance & leave records for the viewed month
        all_attendance_records = Attendance.query.filter(
            extract('year', Attendance.date) == year,
            extract('month', Attendance.date) == month
        ).all()

        all_leave_records = LeaveRequest.query.filter(
            LeaveRequest.status == 'Approved',
            LeaveRequest.start_date <= date(year, month, num_days_in_month),
            LeaveRequest.end_date >= date(year, month, 1)
        ).all()

        # 4. Process data
        attendance_report = {}

        for emp in all_employees:
            attendance_report[emp.id] = {"total_present": 0, "total_absent": 0, "status_map": {}}

        for rec in all_attendance_records:
            if rec.employee_id in attendance_report:
                # Use total_hours to differentiate presence from auto-absence
                if rec.total_hours is not None and rec.total_hours > 0:
                    attendance_report[rec.employee_id]["status_map"][rec.date.day] = 'Present'
                else:
                     attendance_report[rec.employee_id]["status_map"][rec.date.day] = 'Absent'


        for leave in all_leave_records:
            if leave.employee_id in attendance_report:
                day_iterator = leave.start_date
                while day_iterator <= leave.end_date:
                    if day_iterator.year == year and day_iterator.month == month:
                        attendance_report[leave.employee_id]["status_map"][day_iterator.day] = 'Leave'
                    day_iterator += timedelta(days=1)

        # 5. Calculate totals (excluding holidays)
        for emp_id in attendance_report:
            present_days = sum(1 for status in attendance_report[emp_id]["status_map"].values() if status == 'Present')
            attendance_report[emp_id]["total_present"] = present_days

            absent_days = 0
            day_limit = num_days_in_month
            if year == today.year and month == today.month: day_limit = today.day
            for day in range(1, day_limit + 1):
                status = attendance_report[emp_id]["status_map"].get(day)
                if status == 'Absent':
                    absent_days += 1
                elif status is None and day not in holiday_dates:
                    # Days with status None (not present, not absent, not leave) count as Absent up to today, but exclude holidays.
                    absent_days += 1

            attendance_report[emp_id]["total_absent"] = absent_days

        return render_template(
            'attendance.html',
            employee_count=employee_count,
            attendance_count=attendance_count,
            leave_pending=leave_pending,
            active_projects=active_projects,
            all_employees=all_employees,
            attendance_report=attendance_report,
            holiday_dates=holiday_dates,
            **calendar_data
        )

# --- CHECK-IN ROUTE (Handles POST only) ---
@app.route('/check_in', methods=['POST'])
@login_required
def check_in():
    try:
        employee = current_user.employee
        if not employee:
             flash('Employee record not found.', 'danger')
             if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                 return jsonify({'success': False, 'message': 'Employee record not found.'})
             return redirect(url_for('attendance'))

        today = date.today()
        existing_record = Attendance.query.filter_by(employee_id=employee.id, date=today).first()

        if existing_record:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'message': 'You have already checked in today.'})
            flash('You have already checked in today.', 'warning')
            return redirect(url_for('attendance'))

        # Record time in UTC
        new_attendance = Attendance(employee_id=employee.id, check_in_time=datetime.now(timezone.utc))
        db.session.add(new_attendance)
        db.session.commit()

        # *** MODIFIED: Convert time to IST for display ***
        local_tz = pytz.timezone('Asia/Kolkata')
        utc_check_in = new_attendance.check_in_time.replace(tzinfo=timezone.utc)
        local_check_in = utc_check_in.astimezone(local_tz)
        check_in_str = local_check_in.strftime("%I:%M %p %Z")
        display_message = f'Checked in at {check_in_str}'
        # *** END MODIFICATION ***

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'success': True,
                'message': display_message,
                'status': 'checked_in'
            })
        flash(display_message, 'success')
        return redirect(url_for('attendance'))
    except Exception as e:
        db.session.rollback()
        error_msg = f'Error during check in: {str(e)}'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': error_msg})
        flash(error_msg, 'danger')
        return redirect(url_for('attendance'))

# --- CHECK-OUT ROUTE (Handles POST only) ---
@app.route('/check_out', methods=['POST'])
@login_required
def check_out():
    employee = current_user.employee
    if not employee:
         flash('Employee record not found.', 'danger')
         if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
             return jsonify({'success': False, 'message': 'Employee record not found.'})
         return redirect(url_for('attendance'))

    today = date.today()
    record = Attendance.query.filter_by(employee_id=employee.id, date=today).first()

    if not record:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': 'You did not check in today.'})
        flash('You did not check in today.', 'danger')
        return redirect(url_for('attendance'))

    if record.check_out_time:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': 'You have already checked out today.'})
        flash('You have already checked out today.', 'warning')
        return redirect(url_for('attendance'))

    try:
        record.check_out_time = datetime.now(timezone.utc)
        if record.check_in_time:
            # 1. Normalize check-in time: Assume naive database time is UTC
            check_in_utc = record.check_in_time
            if check_in_utc.tzinfo is None or check_in_utc.tzinfo.utcoffset(check_in_utc) is None:
                check_in_utc = check_in_utc.replace(tzinfo=timezone.utc)

            # 2. check_out_time is already aware (saved as datetime.now(timezone.utc) at line 831)
            check_out_utc = record.check_out_time

            # Now both are timezone-aware (UTC) and can be subtracted
            time_diff = check_out_utc - check_in_utc
            record.total_hours = round(time_diff.total_seconds() / 3600, 2)
        else: record.total_hours = 0
        db.session.commit()

        # *** MODIFIED: Convert time to IST for display ***
        local_tz = pytz.timezone('Asia/Kolkata')
        utc_check_out = record.check_out_time.replace(tzinfo=timezone.utc)
        local_check_out = utc_check_out.astimezone(local_tz)
        check_out_str = local_check_out.strftime("%I:%M %p %Z")
        display_message = f'Checked out at {check_out_str}. Total Hours: {record.total_hours or 0}'
        # *** END MODIFICATION ***

        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                'success': True,
                'message': display_message, # Use converted message
                'status': 'checked_out'
            })
        flash(display_message, 'success') # Use converted message
        return redirect(url_for('attendance'))
    except Exception as e:
        db.session.rollback()
        error_msg = f'Error during check out: {str(e)}'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'success': False, 'message': error_msg})
        flash(error_msg, 'danger')
        return redirect(url_for('attendance'))

# --- EXPORT ATTENDANCE (DETAILED) ROUTE ---
@app.route('/export_attendance/<int:year>/<int:month>')
@login_required
def export_attendance(year, month):
    if current_user.role not in ['Admin', 'HR']:
        flash('Unauthorized.', 'danger')
        return redirect(url_for('dashboard'))

    employee_id = request.args.get('employee_id', type=int)

    # Fetch check-in records for the specified month (all employees or specific employee)
    records_query = db.session.query(
        Employee.first_name,
        Employee.last_name,
        Employee.employee_id_str,
        Attendance.date,
        Attendance.check_in_time,
        Attendance.check_out_time,
        Attendance.total_hours
    ).join(Attendance, Employee.id == Attendance.employee_id).filter(
        extract('month', Attendance.date) == month,
        extract('year', Attendance.date) == year
    )

    if employee_id:
        records_query = records_query.filter(Employee.id == employee_id)

    records_query = records_query.order_by(Employee.first_name, Employee.last_name, Attendance.date)

    records = records_query.all()

    if not records:
        flash('No attendance data for this month to export.', 'info')
        return redirect(url_for('attendance', year=year, month=month))

    # *** CORRECTED DATAFRAME CREATION ***
    data_for_df = []
    for rec in records:
        data_for_df.append({
            'Employee Name': f"{rec.first_name or ''} {rec.last_name or ''}".strip(), # Combine names
            'Employee ID': rec.employee_id_str,
            'Date': rec.date,
            'Check In Time (UTC)': rec.check_in_time,
            'Check Out Time (UTC)': rec.check_out_time,
            'Total Hours': rec.total_hours
        })

    df = pd.DataFrame(data_for_df)
    # *** END CORRECTION ***

    if not df.empty:
        df['Date'] = pd.to_datetime(df['Date']).dt.strftime('%Y-%m-%d')
        df['Check In Time (UTC)'] = pd.to_datetime(df['Check In Time (UTC)'], errors='coerce').dt.strftime('%Y-%m-%d %I:%M %p')
        df['Check Out Time (UTC)'] = pd.to_datetime(df['Check Out Time (UTC)'], errors='coerce').dt.strftime('%Y-%m-%d %I:%M %p')
        df.fillna({'Check In Time (UTC)': '', 'Check Out Time (UTC)': '', 'Total Hours': 0.0}, inplace=True)
        # --- ADD THIS LINE ---
        df = df.infer_objects(copy=False)
        # --- END ADDITION ---

    output = io.BytesIO()
    writer = pd.ExcelWriter(output, engine='xlsxwriter')
    if employee_id:
        employee = Employee.query.get(employee_id)
        employee_name = f"{employee.first_name}_{employee.last_name}" if employee else "Unknown"
        sheet_name = f'Attendance_{employee_name}_{year}_{month:02d}'
        filename = f"attendance_report_{employee_name}_{year}_{month:02d}.xlsx"
    else:
        sheet_name = f'Attendance_{year}_{month:02d}'
        filename = f"attendance_report_{year}_{month:02d}.xlsx"

    df.to_excel(writer, sheet_name=sheet_name, index=False)

    # Auto-adjust column widths
    worksheet = writer.sheets[sheet_name]
    for i, col in enumerate(df.columns):
        max_len = max((df[col].astype(str).str.len().max() if not df[col].empty else 0), len(col)) + 2
        worksheet.set_column(i, i, max_len)

    writer.close()
    output.seek(0)

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

# --- *** END OF MODIFIED ATTENDANCE BLOCK *** ---

# --- HOLIDAY TOGGLE ROUTE ---
@app.route('/toggle_holiday', methods=['POST'])
@login_required
def toggle_holiday():
    if current_user.role not in ['Admin', 'HR']:
        return jsonify({'success': False, 'message': 'Permission denied'})

    data = request.get_json()
    date_str = data.get('date')

    if not date_str:
        return jsonify({'success': False, 'message': 'Date is required'})

    try:
        holiday_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'success': False, 'message': 'Invalid date format'})

    # Check if holiday already exists
    existing_holiday = Holiday.query.filter_by(date=holiday_date).first()

    if existing_holiday:
        # Remove holiday
        db.session.delete(existing_holiday)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Holiday removed', 'action': 'removed'})
    else:
        # Add holiday
        new_holiday = Holiday(date=holiday_date, description='Manual holiday')
        db.session.add(new_holiday)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Holiday added', 'action': 'added'})

# --- END HOLIDAY TOGGLE ROUTE ---

# --- SUBMIT WORK ENTRY ROUTE ---
@app.route('/submit_work_entry', methods=['POST'])
@login_required
def submit_work_entry():
    employee = current_user.employee
    if not employee:
        flash('Employee record not found.', 'danger')
        return redirect(url_for('attendance'))

    work_description = request.form.get('work_description', '').strip()
    if not work_description:
        flash('Work description cannot be empty.', 'danger')
        return redirect(url_for('attendance'))

    today = date.today()
    # Check if work entry already exists for today
    existing_entry = WorkEntry.query.filter_by(employee_id=employee.id, date=today).first()
    if existing_entry:
        # Update existing entry
        existing_entry.work_description = work_description
        db.session.commit()
        flash('Work entry updated successfully!', 'success')
    else:
        # Create new entry
        new_entry = WorkEntry(employee_id=employee.id, work_description=work_description)
        db.session.add(new_entry)
        db.session.commit()
        flash('Work entry submitted successfully!', 'success')

    return redirect(url_for('attendance'))

# --- END SUBMIT WORK ENTRY ROUTE ---

# --- DISMISS NOTIFICATION ROUTE ---
@app.route('/dismiss_notification/<int:notification_id>', methods=['POST'])
@login_required
def dismiss_notification(notification_id):
    notification = Notification.query.get(notification_id)
    if not notification:
        return jsonify({'success': False, 'message': 'Notification not found'})

    # Check if notification belongs to current user
    if notification.user_id != current_user.id:
        return jsonify({'success': False, 'message': 'Permission denied'})

    try:
        notification.is_read = True
        db.session.commit()
        return jsonify({'success': True, 'message': 'Notification dismissed'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)})

# --- END DISMISS NOTIFICATION ROUTE ---

# --- GET NOTIFICATIONS ROUTE ---
@app.route('/get_notifications')
@login_required
def get_notifications():
    notifications = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(20).all()
    return jsonify({
        'notifications': [{
            'id': n.id,
            'message': n.message,
            'created_at': n.created_at.isoformat(),
            'is_read': n.is_read
        } for n in notifications]
    })

# --- GET NOTIFICATION COUNT ROUTE ---
@app.route('/get_notification_count')
@login_required
def get_notification_count():
    count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'count': count})

# --- MARK ALL NOTIFICATIONS AS READ ROUTE ---
@app.route('/mark_all_notifications_read', methods=['POST'])
@login_required
def mark_all_notifications_read():
    try:
        Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)})

# --- END NOTIFICATION ROUTES ---


# --- MODIFIED LEAVE ROUTE ---
@app.route('/leave', methods=['GET', 'POST'])
@login_required
def leave_management():
    employee = None
    today = date.today()
    if current_user.role not in ['Admin', 'HR']:
        employee = current_user.employee
        if not employee:
            flash('Employee record not found.', 'danger')
            return redirect(url_for('dashboard'))

    # POST logic remains the same
    if request.method == 'POST':
        if 'request_id' in request.form and current_user.role in ['Admin', 'HR']:
             leave_req = db.session.get(LeaveRequest, int(request.form['request_id']))
             if leave_req:
                 new_status = request.form['status']
                 if new_status in ['Approved', 'Rejected', 'Pending']:
                      leave_req.status = new_status
                      db.session.commit()
                      flash(f'Leave request has been {leave_req.status.lower()}.', 'success')
                 else:
                      flash('Invalid status selected.', 'danger')
             else:
                  flash('Leave request not found.', 'danger')

        elif current_user.role not in ['Admin', 'HR'] and employee:
             try:
                 start_date_str = request.form.get('start_date')
                 end_date_str = request.form.get('end_date')
                 reason = request.form.get('reason', '').strip()

                 if not start_date_str or not end_date_str or not reason:
                         raise ValueError("Start date, end date, and reason are required.")

                 start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                 end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()

                 if start_date > end_date:
                      flash('Start date cannot be after end date.', 'danger')
                 else:
                      leave_req = LeaveRequest(employee_id=employee.id, start_date=start_date, end_date=end_date, reason=reason)
                      db.session.add(leave_req)
                      db.session.commit()
                      flash('Leave request submitted successfully.', 'success')
             except ValueError as ve:
                  flash(f'Invalid data: {ve}', 'danger')
             except Exception as e:
                  db.session.rollback()
                  flash(f'An error occurred: {e}', 'danger')
        else:
             flash('Invalid request.', 'danger')

        return redirect(url_for('leave_management')) # Redirect after POST

    # --- MODIFIED GET request logic ---
    filter_date_str = request.args.get('filter_date') # Use 'filter_date' param
    filter_date = None # Date object for filtering

    if filter_date_str:
        try:
            filter_date = datetime.strptime(filter_date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            filter_date_str = None # Clear invalid string

    if current_user.role in ['Admin', 'HR']:
        query = LeaveRequest.query
        if filter_date:
            query = query.filter(LeaveRequest.start_date <= filter_date,
                                 LeaveRequest.end_date >= filter_date)
        leave_requests = query.order_by(LeaveRequest.start_date.desc(), LeaveRequest.created_at.desc()).all()
    else: # Employee view
        leave_requests = LeaveRequest.query.filter_by(employee_id=employee.id).order_by(LeaveRequest.start_date.desc()).all()

    return render_template('leave.html',
                           leave_requests=leave_requests,
                           filter_date=filter_date,
                           filter_date_str=filter_date_str,
                           today=today
                          )


# --- OTHER ROUTES ---
@app.route('/recruitment')
@login_required
def recruitment(): flash('Under development.', 'info'); return redirect(url_for('dashboard'))

@app.route('/payroll')
@login_required
def payroll():
    if current_user.role not in ['Admin', 'HR']: flash('Permission denied.', 'danger'); return redirect(url_for('dashboard'))
    employees = Employee.query.order_by(Employee.first_name).all()
    return render_template('payroll.html', employees=employees)

@app.route('/helpdesk')
@login_required
def helpdesk(): flash('Use chat widget.', 'info'); return redirect(url_for('dashboard', open_chat='true'))


# --- *** BEGIN NEW QUERY ROUTES *** ---

@app.route('/queries')
@login_required
def queries():
    """
    Main page to list queries.
    - Admin/HR sees all queries.
    - Employee sees only their own queries.
    """
    if current_user.role in ['Admin', 'HR']:
        all_queries = Query.query.order_by(Query.status, Query.created_at.desc()).all()
    else:
        if not current_user.employee:
             flash('Employee record not found. Cannot view queries.', 'danger')
             return redirect(url_for('dashboard'))
        all_queries = Query.query.filter_by(employee_id=current_user.employee.id).order_by(Query.created_at.desc()).all()

    return render_template('queries.html', all_queries=all_queries, title="My Queries")

@app.route('/queries/new', methods=['GET', 'POST'])
@login_required
def new_query():
    """
    Form for an Employee to create a new query.
    """
    if current_user.role not in ['Employee']:
         flash('Only employees can create new queries.', 'info')
         return redirect(url_for('queries'))

    if not current_user.employee:
         flash('Employee record not found. Cannot create query.', 'danger')
         return redirect(url_for('dashboard'))

    if request.method == 'POST':
        subject = request.form.get('subject')
        initial_message = request.form.get('message')

        if not subject or not initial_message:
            flash('Subject and message are required.', 'danger')
            return render_template('queries.html', action='new', title="New Query")

        try:
            # 1. Create the main query "ticket"
            new_query = Query(
                subject=subject,
                employee_id=current_user.employee.id,
                status='Open'
            )
            db.session.add(new_query)
            db.session.flush() # Get the new_query.id before committing

            # 2. Create the first reply (the employee's message)
            first_reply = QueryReply(
                message=initial_message,
                query_id=new_query.id,
                user_id=current_user.id
            )
            db.session.add(first_reply)
            db.session.commit()

            # Create notification for admin about new query
            admin_users = User.query.filter_by(role='Admin').all()
            for admin in admin_users:
                notification = Notification(
                    message=f"New query submitted by {current_user.employee.full_name}: {subject}",
                    user_id=admin.id
                )
                db.session.add(notification)
            db.session.commit()

            flash('Your query has been submitted successfully!', 'success')
            return redirect(url_for('queries'))

        except Exception as e:
            db.session.rollback()
            flash(f'An error occurred: {e}', 'danger')

    return render_template('queries.html', action='new', title="New Query")


@app.route('/queries/view/<int:query_id>', methods=['GET', 'POST'])
@login_required
def view_query(query_id):
    """
    The "chat" view for a single query.
    Employees can only see their own. Admin/HR can see all.
    """
    query = db.session.get(Query, query_id)

    if not query:
        flash('Query not found.', 'danger')
        return redirect(url_for('queries'))

    # Security check: Ensure employee can only see their own ticket
    if current_user.role == 'Employee':
        if not current_user.employee or query.employee_id != current_user.employee.id:
            flash('You do not have permission to view this query.', 'danger')
            return redirect(url_for('queries'))

    if request.method == 'POST':
        # This is for adding a new reply
        message = request.form.get('message')
        if not message:
            flash('Reply message cannot be empty.', 'danger')
        else:
            try:
                new_reply = QueryReply(
                    message=message,
                    query_id=query.id,
                    user_id=current_user.id
                )
                # If admin replies, set status to 'In Progress' (optional)
                if current_user.role in ['Admin', 'HR'] and query.status == 'Open':
                    query.status = 'In Progress'

                db.session.add(new_reply)
                db.session.commit()

                # Create notification for the other party
                if current_user.role == 'Employee':
                    # Notify admin/HR about employee reply
                    admin_users = User.query.filter(User.role.in_(['Admin', 'HR'])).all()
                    for admin in admin_users:
                        notification = Notification(
                            message=f"New reply from {current_user.employee.full_name} on query: {query.subject}",
                            user_id=admin.id,
                            query_id=query.id
                        )
                        db.session.add(notification)
                else:
                    # Notify employee about admin/HR reply
                    employee_user = query.employee.user
                    notification = Notification(
                        message=f"New reply from {current_user.employee.full_name if current_user.employee else 'Admin'} on your query: {query.subject}",
                        user_id=employee_user.id,
                        query_id=query.id
                    )
                    db.session.add(notification)

                db.session.commit()
                flash('Reply sent.', 'success')
                return redirect(url_for('view_query', query_id=query_id)) # Redirect to refresh
            except Exception as e:
                db.session.rollback()
                flash(f'Error sending reply: {e}', 'danger')

    # GET request: Just display the chat
    # Replies are already sorted by date from the model relationship
    return render_template('view_query.html',
                           query=query,
                           title=f"Query: {query.subject}",
                           datetime=datetime,
                           timezone=timezone)

@app.route('/queries/status/<int:query_id>', methods=['POST'])
@login_required
def update_query_status(query_id):
    """
    Admin/HR route to change query status (e.g., Close/Re-open)
    """
    if current_user.role not in ['Admin', 'HR']:
        flash('Permission denied.', 'danger')
        return redirect(url_for('queries'))

    query = db.session.get(Query, query_id)
    if not query:
        flash('Query not found.', 'danger')
        return redirect(url_for('queries'))

    new_status = request.form.get('status')
    if new_status in ['Open', 'In Progress', 'Closed']:
        try:
            query.status = new_status
            db.session.commit()
            flash(f'Query status updated to {new_status}.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating status: {e}', 'danger')
    else:
        flash('Invalid status.', 'danger')

    # Redirect back to the chat view or the main list
    return redirect(request.referrer or url_for('view_query', query_id=query_id))

# --- *** END NEW QUERY ROUTES *** ---

# --- NEW REPLY EDIT/DELETE ROUTES ---

@app.route('/queries/reply/edit/<int:reply_id>', methods=['POST'])
@login_required
def edit_reply(reply_id):
    reply = db.session.get(QueryReply, reply_id)
    if not reply:
        flash('Reply not found.', 'danger')
        return redirect(url_for('queries'))

    # Check if user is the author
    if reply.user_id != current_user.id:
        flash('You can only edit your own replies.', 'danger')
        return redirect(url_for('view_query', query_id=reply.query_id))

    # Check if within 1 hour
    current_time = datetime.now(timezone.utc)
    created_at_aware = reply.created_at.replace(tzinfo=timezone.utc) if reply.created_at.tzinfo is None else reply.created_at
    time_diff = current_time - created_at_aware
    if time_diff.total_seconds() > 3600:  # 1 hour = 3600 seconds
        flash('You can only edit replies within 1 hour of sending.', 'danger')
        return redirect(url_for('view_query', query_id=reply.query_id))

    new_message = request.form.get('message')
    if not new_message:
        flash('Message cannot be empty.', 'danger')
        return redirect(url_for('view_query', query_id=reply.query_id))

    try:
        reply.message = new_message
        db.session.commit()
        flash('Reply updated successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error updating reply: {e}', 'danger')

    return redirect(url_for('view_query', query_id=reply.query_id))

@app.route('/queries/reply/delete/<int:reply_id>', methods=['POST'])
@login_required
def delete_reply(reply_id):
    reply = db.session.get(QueryReply, reply_id)
    if not reply:
        flash('Reply not found.', 'danger')
        return redirect(url_for('queries'))

    # Check if user is the author
    if reply.user_id != current_user.id:
        flash('You can only delete your own replies.', 'danger')
        return redirect(url_for('view_query', query_id=reply.query_id))

    # Check if within 1 hour
    current_time = datetime.now(timezone.utc)
    created_at_aware = reply.created_at.replace(tzinfo=timezone.utc) if reply.created_at.tzinfo is None else reply.created_at
    time_diff = current_time - created_at_aware
    if time_diff.total_seconds() > 3600:  # 1 hour = 3600 seconds
        flash('You can only delete replies within 1 hour of sending.', 'danger')
        return redirect(url_for('view_query', query_id=reply.query_id))

    try:
        db.session.delete(reply)
        db.session.commit()
        flash('Reply deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting reply: {e}', 'danger')

    return redirect(url_for('view_query', query_id=reply.query_id))

# --- END REPLY EDIT/DELETE ROUTES ---

@app.route('/download_resume/<int:employee_id>')
@login_required
def download_resume(employee_id):
    employee = db.session.get(Employee, employee_id)
    if not employee:
        flash('Employee not found.', 'danger')
        return redirect(url_for('employee_management'))

    # Allow users to download their own resume, Admins/HR can download anyone's
    if employee.user_id != current_user.id and current_user.role not in ['Admin', 'HR']:
        flash('Permission denied.', 'danger')
        return redirect(url_for('dashboard'))

    if not employee.resume_file:
        flash('No resume uploaded for this employee.', 'warning')
        return redirect(url_for('view_employee', employee_id=employee_id))

    resume_path = os.path.join(app.config['UPLOAD_FOLDER'], employee.resume_file)
    if not os.path.exists(resume_path):
        flash('Resume file not found.', 'danger')
        return redirect(url_for('view_employee', employee_id=employee_id))

    return send_file(resume_path, as_attachment=True, download_name=employee.resume_file)

# *** MODIFICATION: Commented out old /performance route ***
# @app.route('/performance')
# @login_required
# def performance(): flash('Under development.', 'info'); return redirect(url_for('dashboard'))

@app.route('/settings')
@login_required
def settings():
    return render_template('settings.html')

@app.route('/change_password', methods=['POST'])
@login_required
def change_password():
    old_password = request.form.get('old_password')
    new_password = request.form.get('new_password')
    confirm_password = request.form.get('confirm_password')

    if not old_password or not new_password or not confirm_password:
        flash('All fields are required.', 'danger')
        return redirect(url_for('settings'))

    if not current_user.check_password(old_password):
        flash('Old password is incorrect.', 'danger')
        return redirect(url_for('settings'))

    if new_password != confirm_password:
        flash('New passwords do not match.', 'danger')
        return redirect(url_for('settings'))

    if len(new_password) < 6:
        flash('New password must be at least 6 characters long.', 'danger')
        return redirect(url_for('settings'))

    try:
        current_user.set_password(new_password)
        db.session.commit()

        # Create activity log for password change
        activity = Activity(
            type='password_change',
            text=f"User {current_user.username} changed their password",
            user_id=current_user.id
        )
        db.session.add(activity)
        db.session.commit()

        flash('Password changed successfully!', 'success')
        return redirect(url_for('dashboard'))
    except Exception as e:
        db.session.rollback()
        flash(f'An error occurred: {e}', 'danger')
        return redirect(url_for('settings'))

@app.route('/reports', defaults={'selected_date': None}, methods=['GET'])
@app.route('/reports/<selected_date>', methods=['GET'])
@login_required
def reports(selected_date):
    if current_user.role not in ['Admin', 'HR']:
        flash('Permission denied.', 'danger')
        return redirect(url_for('dashboard'))

    today = date.today()

    # Handle date selection
    if selected_date:
        try:
            selected_date_obj = datetime.strptime(selected_date, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            selected_date_obj = today
    else:
        selected_date_obj = today

    selected_date_str = selected_date_obj.strftime('%Y-%m-%d')

    # Get work entries for the selected date with employee details
    work_entries = db.session.query(WorkEntry, Employee).join(Employee).filter(
        WorkEntry.date == selected_date_obj
    ).order_by(WorkEntry.id.desc()).all()

    return render_template('work.html',
                          work_entries=work_entries,
                          selected_date=selected_date_obj,
                          selected_date_str=selected_date_str,
                          today=today,
                          title=f"Employee Work Entries - {selected_date_obj.strftime('%d %b %Y')}")


# --- Main Execution ---
if __name__ == '__main__':
    app.run(debug=True)