from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.dashboard_controler import *

dashboard_bp = Blueprint('dashboard_bp', __name__)

@dashboard_bp.route('/dashboard', methods=['GET'])
@jwt_required()
def get_dashboard():
    return get_dashboard_controller()
