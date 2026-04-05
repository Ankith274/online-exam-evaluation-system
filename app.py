import os
import json
import csv
import io
from datetime import datetime
from flask import Flask, render_template, redirect, url_for, flash, request, send_file, make_response
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, current_user, login_user, logout_user, login_required
from flask_bcrypt import Bcrypt
from models import db, User, Subject, Exam, Question, Result, StudentResponse, ProctoringLog, AuditLog
import base64
import numpy as np
import cv2

try:
    from proctoring import ProctoringEngine
    proctor_engine = ProctoringEngine()
except ImportError:
    print("Warning: proctoring engine could not be loaded. Ensure mediapipe and opencv-python are installed.")
    proctor_engine = None

app = Flask(__name__)
app.config['SECRET_KEY'] = '1234567890supersecretkey'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///exam_sys.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'

# --- Jinja2 custom filter ---
@app.template_filter('fromjson')
def fromjson_filter(value):
    return json.loads(value)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

@app.route('/')
def index():
    if current_user.is_authenticated:
        if current_user.role == 'Admin':
            return redirect(url_for('admin_dashboard'))
        elif current_user.role == 'Teacher':
            return redirect(url_for('teacher_dashboard'))
        elif current_user.role == 'Student':
            return redirect(url_for('student_dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        
        if user and bcrypt.check_password_hash(user.password, password):
            if not user.is_approved and user.role != 'Admin':
                flash('Your account is pending admin approval.', 'warning')
                return redirect(url_for('login'))
            login_user(user)
            
            # Log the login
            db.session.add(AuditLog(user_id=user.id, action='Login', ip_address=request.remote_addr))
            db.session.commit()
            
            flash('Logged in successfully.', 'success')
            return redirect(url_for('index'))
        else:
            flash('Login Unsuccessful. Please check username and password', 'danger')
            
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        role = request.form.get('role')
        
        if User.query.filter_by(username=username).first():
            flash('Username already exists.', 'danger')
            return redirect(url_for('register'))
            
        hashed_password = bcrypt.generate_password_hash(password).decode('utf-8')
        is_approved = True if role == 'Admin' else False
        
        user = User(username=username, password=hashed_password, role=role, is_approved=is_approved)
        db.session.add(user)
        db.session.commit()
        
        flash('Account created! Please wait for admin approval.', 'success')
        return redirect(url_for('login'))
        
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/admin_dashboard')
@login_required
def admin_dashboard():
    if current_user.role != 'Admin':
        return redirect(url_for('index'))
    total_students = User.query.filter_by(role='Student').count()
    total_teachers = User.query.filter_by(role='Teacher').count()
    total_subjects = Subject.query.count()
    pending_users = User.query.filter_by(is_approved=False).all()
    subjects = Subject.query.all()
    return render_template('admin_dashboard.html', total_students=total_students, total_teachers=total_teachers, total_subjects=total_subjects, pending_users=pending_users, subjects=subjects)

@app.route('/approve_user/<int:user_id>', methods=['POST'])
@login_required
def approve_user(user_id):
    if current_user.role != 'Admin':
        return redirect(url_for('index'))
    user = User.query.get_or_404(user_id)
    user.is_approved = True
    db.session.commit()
    flash(f'User {user.username} approved successfully.', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/delete_user/<int:user_id>', methods=['POST'])
@login_required
def delete_user(user_id):
    if current_user.role != 'Admin':
        return redirect(url_for('index'))
    user = User.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash(f'User {user.username} rejected/deleted.', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/create_subject', methods=['POST'])
@login_required
def create_subject():
    if current_user.role != 'Admin':
        return redirect(url_for('index'))
    subj_name = request.form.get('subject_name')
    if Subject.query.filter_by(name=subj_name).first():
        flash('Subject already exists.', 'danger')
    else:
        new_subj = Subject(name=subj_name, created_by=current_user.id)
        db.session.add(new_subj)
        db.session.commit()
        flash('Subject created successfully.', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/delete_subject/<int:subject_id>', methods=['POST'])
@login_required
def delete_subject(subject_id):
    if current_user.role != 'Admin':
        return redirect(url_for('index'))
    subject = Subject.query.get_or_404(subject_id)
    db.session.delete(subject)
    db.session.commit()
    flash('Subject deleted successfully.', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/teacher_dashboard')
@login_required
def teacher_dashboard():
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    exams = Exam.query.filter_by(teacher_id=current_user.id).order_by(Exam.created_on.desc()).all()
    subjects = Subject.query.all()
    return render_template('teacher_dashboard.html', exams=exams, subjects=subjects)

@app.route('/create_exam', methods=['POST'])
@login_required
def create_exam():
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    
    title = request.form.get('title')
    duration = request.form.get('duration')
    subject_id = request.form.get('subject_id')
    
    new_exam = Exam(title=title, duration=int(duration), subject_id=int(subject_id), teacher_id=current_user.id)
    db.session.add(new_exam)
    db.session.commit()
    
    db.session.add(AuditLog(user_id=current_user.id, action=f'Created Exam: {title}', ip_address=request.remote_addr))
    db.session.commit()
    
    flash('Exam created successfully!', 'success')
    return redirect(url_for('teacher_dashboard'))

@app.route('/delete_exam/<int:exam_id>', methods=['POST'])
@login_required
def delete_exam(exam_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    exam = Exam.query.get_or_404(exam_id)
    if exam.teacher_id == current_user.id:
        db.session.delete(exam)
        db.session.commit()
        flash('Exam deleted.', 'success')
    return redirect(url_for('teacher_dashboard'))

@app.route('/manage_questions/<int:exam_id>', methods=['GET'])
@login_required
def manage_questions(exam_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    exam = Exam.query.get_or_404(exam_id)
    if exam.teacher_id != current_user.id:
        return redirect(url_for('teacher_dashboard'))
    import json
    # parse the json strings for the template
    for q in exam.questions:
        if q.options:
            q.parsed_options = json.loads(q.options)
    return render_template('manage_questions.html', exam=exam)

@app.route('/add_question/<int:exam_id>', methods=['POST'])
@login_required
def add_question(exam_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    import json
    exam = Exam.query.get_or_404(exam_id)
    if exam.teacher_id != current_user.id:
        return redirect(url_for('teacher_dashboard'))
        
    q_type = request.form.get('type')
    content = request.form.get('content')
    marks = int(request.form.get('marks', 1))
    difficulty = request.form.get('difficulty', 'Medium')
    
    options = {}
    correct_answer = ''
    
    if q_type == 'MCQ':
        options = {
            'A': request.form.get('option_a'),
            'B': request.form.get('option_b'),
            'C': request.form.get('option_c'),
            'D': request.form.get('option_d')
        }
        correct_answer = request.form.get('correct_option') # A, B, C, D
    elif q_type == 'TF':
        options = {'True': 'True', 'False': 'False'}
        correct_answer = request.form.get('correct_tf') # True or False

    question = Question(exam_id=exam.id, type=q_type, content=content, 
                        options=json.dumps(options) if options else None, 
                        correct_answer=correct_answer, marks=marks, difficulty=difficulty)
    db.session.add(question)
    
    # Update exam total marks
    exam.total_marks += marks
    db.session.commit()
    
    flash('Question added successfully.', 'success')
    return redirect(url_for('manage_questions', exam_id=exam.id))
    
@app.route('/delete_question/<int:question_id>', methods=['POST'])
@login_required
def delete_question(question_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    question = Question.query.get_or_404(question_id)
    exam = Exam.query.get(question.exam_id)
    if exam.teacher_id == current_user.id:
        exam.total_marks -= question.marks
        db.session.delete(question)
        db.session.commit()
        flash('Question deleted.', 'success')
    return redirect(url_for('manage_questions', exam_id=exam.id))

@app.route('/exam_results/<int:exam_id>', methods=['GET'])
@login_required
def exam_results(exam_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    exam = Exam.query.get_or_404(exam_id)
    if exam.teacher_id != current_user.id:
        return redirect(url_for('teacher_dashboard'))
    return render_template('exam_results.html', exam=exam)

@app.route('/student_dashboard')
@login_required
def student_dashboard():
    if current_user.role != 'Student':
        return redirect(url_for('index'))
    taken_exam_ids = [r.exam_id for r in current_user.results]
    if taken_exam_ids:
        available_exams = Exam.query.filter(~Exam.id.in_(taken_exam_ids)).all()
    else:
        available_exams = Exam.query.all()
    results = Result.query.filter_by(student_id=current_user.id).order_by(Result.completed_at.desc()).all()
    return render_template('student_dashboard.html', available_exams=available_exams, results=results)

@app.route('/take_exam/<int:exam_id>', methods=['GET'])
@login_required
def take_exam(exam_id):
    if current_user.role != 'Student':
        return redirect(url_for('index'))
    
    # Check for existing completed result
    existing_result = Result.query.filter_by(student_id=current_user.id, exam_id=exam_id).first()
    if existing_result and existing_result.status == 'Completed':
        flash('You have already taken this exam.', 'warning')
        return redirect(url_for('student_dashboard'))
    
    # Create or get "In Progress" result for proctoring IDs
    if not existing_result:
        exam = Exam.query.get_or_404(exam_id)
        existing_result = Result(student_id=current_user.id, exam_id=exam_id, score=0, total_marks=exam.total_marks, status='In Progress')
        db.session.add(existing_result)
        db.session.commit()
    
    exam = Exam.query.get_or_404(exam_id)
    import json
    for q in exam.questions:
        if q.options:
            q.parsed_options = json.loads(q.options)
    return render_template('take_exam.html', exam=exam, result_id=existing_result.id)

@app.route('/submit_exam/<int:exam_id>', methods=['POST'])
@login_required
def submit_exam(exam_id):
    if current_user.role != 'Student':
        return redirect(url_for('index'))
        
    result = Result.query.filter_by(student_id=current_user.id, exam_id=exam_id, status='In Progress').first()
    if not result:
        flash('Exam session not found or already submitted.', 'warning')
        return redirect(url_for('student_dashboard'))
        
    exam = Exam.query.get_or_404(exam_id)
    score = 0
    
    for q in exam.questions:
        student_answer = request.form.get(f'q_{q.id}')
        is_correct = False
        if student_answer and student_answer == q.correct_answer:
            score += q.marks
            is_correct = True
        
        # Save individual response
        resp = StudentResponse(result_id=result.id, question_id=q.id, 
                               selected_answer=student_answer, is_correct=is_correct)
        db.session.add(resp)
            
    result.score = score
    result.status = 'Completed'
    result.completed_at = datetime.utcnow()
    db.session.commit()
    
    flash(f'Exam submitted successfully! You scored {score} out of {result.total_marks}.', 'success')
    return redirect(url_for('student_dashboard'))

# ─── Evaluation & Report Module ────────────────────────────────────────

@app.route('/view_report/<int:result_id>')
@login_required
def view_report(result_id):
    result = Result.query.get_or_404(result_id)
    if result.student_id != current_user.id:
        flash('Access denied.', 'danger')
        return redirect(url_for('student_dashboard'))
    return render_template('view_report.html', result=result)

@app.route('/download_scorecard/<int:result_id>')
@login_required
def download_scorecard(result_id):
    result = Result.query.get_or_404(result_id)
    if result.student_id != current_user.id:
        flash('Access denied.', 'danger')
        return redirect(url_for('student_dashboard'))
    
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
        from reportlab.lib.enums import TA_CENTER, TA_LEFT

        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm,
                                leftMargin=2*cm, rightMargin=2*cm)
        styles = getSampleStyleSheet()

        pct = (result.score / result.total_marks * 100) if result.total_marks > 0 else 0
        grade = 'A+' if pct >= 90 else 'A' if pct >= 80 else 'B' if pct >= 70 else 'C' if pct >= 60 else 'D' if pct >= 50 else 'F'
        status = 'PASSED' if pct >= 40 else 'FAILED'
        status_color = colors.HexColor('#16a34a') if pct >= 40 else colors.HexColor('#dc2626')

        title_style = ParagraphStyle('title', fontSize=24, textColor=colors.HexColor('#4f46e5'),
                                     alignment=TA_CENTER, fontName='Helvetica-Bold', spaceAfter=6)
        sub_style  = ParagraphStyle('sub', fontSize=12, textColor=colors.grey,
                                    alignment=TA_CENTER, spaceAfter=20)
        body_style = ParagraphStyle('body', fontSize=11, textColor=colors.HexColor('#1e293b'),
                                    spaceAfter=6)
        label_style = ParagraphStyle('label', fontSize=9, textColor=colors.grey,
                                     fontName='Helvetica', spaceAfter=2)

        elems = []
        elems.append(Paragraph('EvalFlow AI — Result Scorecard', title_style))
        elems.append(Paragraph(f'{result.exam.title}  |  {result.exam.subject.name}', sub_style))
        elems.append(HRFlowable(width='100%', thickness=1, color=colors.HexColor('#e0e7ff')))
        elems.append(Spacer(1, 0.5*cm))

        # Summary table
        summary_data = [
            ['Student', 'Score', 'Percentage', 'Grade', 'Status'],
            [result.student.username,
             f"{result.score:.0f} / {result.total_marks}",
             f"{pct:.1f}%",
             grade,
             status]
        ]
        ts = TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#4f46e5')),
            ('TEXTCOLOR', (0,0), (-1,0), colors.white),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,-1), 11),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.HexColor('#f8faff'), colors.white]),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#e0e7ff')),
            ('ROUNDEDCORNERS', [6]),
            ('TOPPADDING', (0,0), (-1,-1), 8),
            ('BOTTOMPADDING', (0,0), (-1,-1), 8),
            ('TEXTCOLOR', (4,1), (4,1), status_color),
            ('FONTNAME', (4,1), (4,1), 'Helvetica-Bold'),
        ])
        t = Table(summary_data, colWidths=[4*cm, 3*cm, 3*cm, 2.5*cm, 2.5*cm])
        t.setStyle(ts)
        elems.append(t)
        elems.append(Spacer(1, 0.75*cm))

        # Per-question breakdown
        elems.append(Paragraph('Question Breakdown', ParagraphStyle('h2', fontSize=14, fontName='Helvetica-Bold',
                                                                     textColor=colors.HexColor('#4f46e5'), spaceAfter=8)))
        q_data = [['#', 'Question', 'Your Answer', 'Correct?', 'Marks']]
        for i, resp in enumerate(result.responses, 1):
            q = resp.question
            q_data.append([
                str(i),
                Paragraph(q.content[:80] + ('...' if len(q.content) > 80 else ''), body_style),
                resp.selected_answer or '—',
                '✓' if resp.is_correct else '✗',
                f"{q.marks if resp.is_correct else 0}/{q.marks}"
            ])
        qt = Table(q_data, colWidths=[1*cm, 8*cm, 2.5*cm, 2*cm, 1.5*cm])
        qt.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#f1f5f9')),
            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE', (0,0), (-1,-1), 9),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('ALIGN', (1,0), (1,-1), 'LEFT'),
            ('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#e2e8f0')),
            ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.HexColor('#f8faff'), colors.white]),
            ('TEXTCOLOR', (3,1), (3,-1), colors.HexColor('#16a34a')),
            ('TOPPADDING', (0,0), (-1,-1), 5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 5),
        ]))
        elems.append(qt)
        elems.append(Spacer(1, 0.5*cm))
        elems.append(Paragraph(f'Generated on {datetime.utcnow().strftime("%Y-%m-%d %H:%M")} UTC by EvalFlow AI',
                               ParagraphStyle('footer', fontSize=8, textColor=colors.grey, alignment=TA_CENTER)))

        doc.build(elems)
        buf.seek(0)
        return send_file(buf, as_attachment=True,
                         download_name=f'scorecard_{result.student.username}_{result.exam_id}.pdf',
                         mimetype='application/pdf')
    except Exception as e:
        flash(f'PDF generation failed: {str(e)}', 'danger')
        return redirect(url_for('view_report', result_id=result_id))


@app.route('/export_results_csv/<int:exam_id>')
@login_required
def export_results_csv(exam_id):
    if current_user.role != 'Teacher':
        return redirect(url_for('index'))
    exam = Exam.query.get_or_404(exam_id)
    if exam.teacher_id != current_user.id:
        return redirect(url_for('teacher_dashboard'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Student', 'Score', 'Total Marks', 'Percentage', 'Grade', 'Status', 'Submitted At', 'Violations'])

    for result in exam.results:
        if result.status != 'Completed':
            continue
        pct = (result.score / result.total_marks * 100) if result.total_marks > 0 else 0
        grade = 'A+' if pct >= 90 else 'A' if pct >= 80 else 'B' if pct >= 70 else 'C' if pct >= 60 else 'D' if pct >= 50 else 'F'
        status = 'Passed' if pct >= 40 else 'Failed'
        violations = len(result.proctoring_logs)
        writer.writerow([result.student.username, f"{result.score:.0f}", result.total_marks,
                         f"{pct:.1f}%", grade, status,
                         result.completed_at.strftime('%Y-%m-%d %H:%M'), violations])

    output.seek(0)
    response = make_response(output.getvalue())
    response.headers['Content-Disposition'] = f'attachment; filename=results_{exam_id}.csv'
    response.headers['Content-Type'] = 'text/csv'
    return response


@app.route('/log_proctoring/<int:result_id>', methods=['POST'])
@login_required
def log_proctoring(result_id):
    """Receives proctoring events from browser JS and logs them."""
    data = request.get_json(silent=True) or {}
    event_type = data.get('event_type', 'Unknown')
    details = data.get('details', '')
    confidence = float(data.get('confidence', 1.0))

    log = ProctoringLog(result_id=result_id, event_type=event_type,
                        details=details, confidence=confidence)
    db.session.add(log)
    db.session.commit()
    return {'status': 'logged'}, 200


@app.route('/analyze_frame/<int:result_id>', methods=['POST'])
@login_required
def analyze_frame(result_id):
    if not proctor_engine:
        return {'status': 'error', 'message': 'Proctoring engine offline'}, 500
        
    data = request.get_json(silent=True) or {}
    image_b64 = data.get('image')
    if not image_b64:
        return {'status': 'error', 'message': 'No image provided'}, 400
        
    try:
        if ',' in image_b64:
            header, encoded = image_b64.split(',', 1)
        else:
            encoded = image_b64
            
        img_data = base64.b64decode(encoded)
        nparr = np.frombuffer(img_data, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        analysis = proctor_engine.analyze_frame(frame)
        
        # Check for severe violations (cell phone detected)
        if analysis.get('cell_phone_detected'):
            log = ProctoringLog(result_id=result_id, event_type='Critical Violation', details='Cell Phone Detected', confidence=1.0)
            db.session.add(log)
            # Fetch result and suspend
            result_obj = Result.query.get(result_id)
            if result_obj and result_obj.status != 'Suspended':
                result_obj.status = 'Suspended'
                # Record Audit log
                audit = AuditLog(user_id=current_user.id, action=f"Exam Auto-Suspended for User {current_user.username}", details="Cell Phone Detected", ip_address=request.remote_addr)
                db.session.add(audit)
            db.session.commit()
            return {'status': 'suspended', 'analysis': analysis}, 200

        # Log to DB if suspicious
        if analysis.get('multiple_faces_detected'):
            log = ProctoringLog(result_id=result_id, event_type='Suspicious Behavior', details='Multiple People Detected', confidence=1.0)
            db.session.add(log)
            db.session.commit()
        elif not analysis.get('face_detected'):
            log = ProctoringLog(result_id=result_id, event_type='Face Lost', details='No face detected in webcam', confidence=1.0)
            db.session.add(log)
            db.session.commit()
        elif analysis.get('looking_away'):
            log = ProctoringLog(result_id=result_id, event_type='Suspicious Behavior', details=analysis.get('suspicious_status'), confidence=0.85)
            db.session.add(log)
            db.session.commit()
            
        return {'status': 'success', 'analysis': analysis}, 200
    except Exception as e:
        return {'status': 'error', 'message': str(e)}, 500


@app.route('/api/get_questions/<int:exam_id>')
@login_required
def get_questions(exam_id):
    """API Example implementation for retrieving questions"""
    exam = Exam.query.get_or_404(exam_id)
    questions_list = []
    for q in exam.questions:
        questions_list.append({
            'id': q.id,
            'content': q.content,
            'type': q.type,
            'marks': q.marks,
            'difficulty': q.difficulty
        })
    from flask import jsonify
    return jsonify(questions_list)


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(role='Admin').first():
            hashed_password = bcrypt.generate_password_hash('admin123').decode('utf-8')
            admin = User(username='admin', password=hashed_password, role='Admin', is_approved=True)
            db.session.add(admin)
            db.session.commit()
            print("Default admin created: admin / admin123")
    app.run(debug=True, port=5000)
