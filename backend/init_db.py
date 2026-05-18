"""
Database Initialization Script
Run this after setting up PostgreSQL
"""

from app.models.database import init_db, SessionLocal, DataSource, Alert, Query
from app.config import settings

def initialize_database():
    """Initialize database with tables"""
    print("🔧 Initializing database...")
    
    try:
        # Create all tables
        init_db()
        print("✅ Database tables created successfully!")
        
        # Test connection
        db = SessionLocal()
        db.close()
        print("✅ Database connection verified!")
        
        print("\n🎉 Database initialization complete!")
        print(f"📊 Database: {settings.DATABASE_URL.split('@')[1]}")
        
    except Exception as e:
        print(f"❌ Error initializing database: {e}")
        print("\nTroubleshooting:")
        print("1. Check PostgreSQL is running: sudo systemctl status postgresql")
        print("2. Verify database credentials in .env file")
        print("3. Ensure database 'ai_engine' exists")
        return False
    
    return True

if __name__ == "__main__":
    initialize_database()