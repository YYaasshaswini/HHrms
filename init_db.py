from app import app
from models import db, User, Employee

with app.app_context():
    db.create_all()
    if not User.query.filter_by(username='admin@hrms.com').first():
        admin_user = User(username='admin@hrms.com', role='Admin')
        admin_user.set_password('admin123')
        admin_employee = Employee(
            user=admin_user,
            first_name='Admin',
            last_name='Istrator',
            email='admin@hrms.com',
            department='IT',
            designation='System Admin',
            employee_id_str='ADMIN001',
            salary=0
        )
        db.session.add(admin_user)
        db.session.add(admin_employee)

    if not User.query.filter_by(username='john.doe@hrms.com').first():
        emp_user = User(username='john.doe@hrms.com', role='Employee')
        emp_user.set_password('john123')
        john_employee = Employee(
            user=emp_user,
            first_name='John',
            last_name='Doe',
            email='john.doe@hrms.com',
            department='Sales',
            designation='Sales Representative',
            employee_id_str='EMP001',
            salary=50000
        )
        db.session.add(emp_user)
        db.session.add(john_employee)

    db.session.commit()
    print('Database initialized and default users created.')