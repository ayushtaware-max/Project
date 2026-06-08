from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager, create_access_token, jwt_required, get_jwt_identity
import sqlite3
import bcrypt
from datetime import datetime, timedelta
import os

app = Flask(__name__, static_folder='static', static_url_path='')
app.config['SECRET_KEY'] = 'your-secret-key-change-this'
app.config['JWT_SECRET_KEY'] = 'jwt-secret-key-change-this'
app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(days=7)

CORS(app)
jwt = JWTManager(app)

# Database setup
DATABASE = 'timesheet.db'

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    # Create tables
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            full_name TEXT NOT NULL,
            role TEXT DEFAULT 'consultant',
            leave_balance REAL DEFAULT 12
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            punch_in_time TEXT,
            punch_out_time TEXT,
            hours_worked REAL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(user_id, date)
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            leave_type TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            days_count REAL DEFAULT 1,
            status TEXT DEFAULT 'pending',
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    
    # Insert demo user
    demo_password = bcrypt.hashpw('demo123'.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    cursor.execute('SELECT id FROM users WHERE email = ?', ('sarah@consultpro.com',))
    if not cursor.fetchone():
        cursor.execute('''
            INSERT INTO users (username, email, password, full_name, leave_balance)
            VALUES (?, ?, ?, ?, ?)
        ''', ('sarah.consultant', 'sarah@consultpro.com', demo_password, 'Sarah Johnson', 12))
        
        # Get user id
        cursor.execute('SELECT id FROM users WHERE email = ?', ('sarah@consultpro.com',))
        user = cursor.fetchone()
        user_id = user['id']
        
        # Demo attendance
        demo_data = [
            ('2026-06-01', '09:00', '17:00', 8),
            ('2026-06-02', '09:15', '17:30', 8.25),
            ('2026-06-03', '09:00', '17:00', 8),
            ('2026-06-04', '08:45', '16:45', 8),
            ('2026-06-05', '09:30', '18:00', 8.5)
        ]
        for date, punch_in, punch_out, hours in demo_data:
            cursor.execute('''
                INSERT INTO attendance (user_id, date, punch_in_time, punch_out_time, hours_worked)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, date, punch_in, punch_out, hours))
    
    conn.commit()
    conn.close()
    print("Database initialized!")

# Initialize database
init_db()

# Routes
@app.route('/api/health')
def health():
    return jsonify({'status': 'OK'})

@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    email = data.get('email')
    password = data.get('password')
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM users WHERE email = ?', (email,))
    user = cursor.fetchone()
    conn.close()
    
    if not user or not bcrypt.checkpw(password.encode('utf-8'), user['password'].encode('utf-8')):
        return jsonify({'error': 'Invalid credentials'}), 401
    
    token = create_access_token(identity=str(user['id']))
    return jsonify({
        'success': True,
        'token': token,
        'user': {
            'id': user['id'],
            'email': user['email'],
            'full_name': user['full_name'],
            'leave_balance': user['leave_balance']
        }
    })

@app.route('/api/auth/me', methods=['GET'])
@jwt_required()
def get_me():
    user_id = int(get_jwt_identity())
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT id, email, full_name, leave_balance FROM users WHERE id = ?', (user_id,))
    user = cursor.fetchone()
    conn.close()
    return jsonify(dict(user))

@app.route('/api/attendance', methods=['GET'])
@jwt_required()
def get_attendance():
    user_id = int(get_jwt_identity())
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT date, punch_in_time, punch_out_time, hours_worked 
        FROM attendance WHERE user_id = ? ORDER BY date DESC
    ''', (user_id,))
    records = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(records)

@app.route('/api/attendance/punch-in', methods=['POST'])
@jwt_required()
def punch_in():
    user_id = int(get_jwt_identity())
    today = datetime.now().strftime('%Y-%m-%d')
    now = datetime.now().strftime('%H:%M')
    
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('SELECT id FROM attendance WHERE user_id = ? AND date = ?', (user_id, today))
    existing = cursor.fetchone()
    
    if existing:
        cursor.execute('UPDATE attendance SET punch_in_time = ? WHERE id = ?', (now, existing['id']))
    else:
        cursor.execute('INSERT INTO attendance (user_id, date, punch_in_time) VALUES (?, ?, ?)', (user_id, today, now))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'punch_in_time': now})

@app.route('/api/attendance/punch-out', methods=['POST'])
@jwt_required()
def punch_out():
    user_id = int(get_jwt_identity())
    today = datetime.now().strftime('%Y-%m-%d')
    out_time = datetime.now().strftime('%H:%M')
    
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('SELECT punch_in_time FROM attendance WHERE user_id = ? AND date = ?', (user_id, today))
    record = cursor.fetchone()
    
    if not record or not record['punch_in_time']:
        conn.close()
        return jsonify({'error': 'Please punch in first'}), 400
    
    # Calculate hours
    def to_hours(t):
        h, m = map(int, t.split(':'))
        return h + m/60
    
    hours = round(to_hours(out_time) - to_hours(record['punch_in_time']), 2)
    
    cursor.execute('''
        UPDATE attendance SET punch_out_time = ?, hours_worked = ? 
        WHERE user_id = ? AND date = ?
    ''', (out_time, hours, user_id, today))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'punch_out_time': out_time, 'hours_worked': hours})

@app.route('/api/attendance/reset-demo', methods=['POST'])
@jwt_required()
def reset_demo():
    user_id = int(get_jwt_identity())
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('DELETE FROM attendance WHERE user_id = ?', (user_id,))
    
    demo_data = [
        ('2026-06-01', '09:00', '17:00', 8),
        ('2026-06-02', '09:15', '17:30', 8.25),
        ('2026-06-03', '09:00', '17:00', 8),
        ('2026-06-04', '08:45', '16:45', 8),
        ('2026-06-05', '09:30', '18:00', 8.5)
    ]
    
    for date, punch_in, punch_out, hours in demo_data:
        cursor.execute('''
            INSERT INTO attendance (user_id, date, punch_in_time, punch_out_time, hours_worked)
            VALUES (?, ?, ?, ?, ?)
        ''', (user_id, date, punch_in, punch_out, hours))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'Demo data restored'})

@app.route('/api/leave', methods=['GET'])
@jwt_required()
def get_leaves():
    user_id = int(get_jwt_identity())
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, leave_type, start_date, end_date, status 
        FROM leave_requests WHERE user_id = ? ORDER BY created_at DESC
    ''', (user_id,))
    leaves = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify(leaves)

@app.route('/api/leave', methods=['POST'])
@jwt_required()
def submit_leave():
    user_id = int(get_jwt_identity())
    data = request.get_json()
    
    leave_type = data.get('leave_type')
    start_date = data.get('start_date')
    end_date = data.get('end_date')
    
    if not leave_type or not start_date or not end_date:
        return jsonify({'error': 'Missing fields'}), 400
    
    start = datetime.strptime(start_date, '%Y-%m-%d')
    end = datetime.strptime(end_date, '%Y-%m-%d')
    days = (end - start).days + 1
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO leave_requests (user_id, leave_type, start_date, end_date, days_count)
        VALUES (?, ?, ?, ?, ?)
    ''', (user_id, leave_type, start_date, end_date, days))
    
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'Leave request submitted'})

@app.route('/api/leave/balance', methods=['GET'])
@jwt_required()
def get_balance():
    user_id = int(get_jwt_identity())
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT leave_balance FROM users WHERE id = ?', (user_id,))
    row = cursor.fetchone()
    conn.close()
    return jsonify({'leave_balance': row['leave_balance'] if row else 12})

@app.route('/api/dashboard', methods=['GET'])
@jwt_required()
def get_dashboard():
    user_id = int(get_jwt_identity())
    current_month = datetime.now().strftime('%Y-%m')
    
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT COUNT(*) as present_days, COALESCE(SUM(hours_worked), 0) as total_hours
        FROM attendance WHERE user_id = ? AND strftime('%Y-%m', date) = ?
    ''', (user_id, current_month))
    stats = cursor.fetchone()
    
    cursor.execute('SELECT leave_balance FROM users WHERE id = ?', (user_id,))
    user = cursor.fetchone()
    
    conn.close()
    
    return jsonify({
        'present_days': stats['present_days'] if stats else 0,
        'total_hours': stats['total_hours'] if stats else 0,
        'leave_balance': user['leave_balance'] if user else 12
    })

# Serve frontend
@app.route('/')
def index():
    return send_from_directory('static', 'index.html')

if __name__ == '__main__':
    print("🚀 Server running on http://localhost:5000")
    print("📝 Demo Login: sarah@consultpro.com / demo123")
    import os

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
    )