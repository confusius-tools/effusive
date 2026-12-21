function motorBackend = moveToPosition(motorBackend, targetPositionMm)
% Move the motor backend to an absolute position.
%
% Parameters
% ----------
% motorBackend : struct
%     Backend descriptor returned by `effusive.motor.createBackend`.
% targetPositionMm : double
%     Absolute target position in millimeters.
%
% Returns
% -------
% motorBackend : struct
%     Updated backend descriptor.
    arguments
        motorBackend (1, 1) struct
        targetPositionMm (1, 1) double
    end

    switch motorBackend.kind
        case 'dummy'
            motorBackend.currentPositionMm = targetPositionMm;
        case 'real'
            motorBackend.handle.moveTo(targetPositionMm);
            motorBackend.currentPositionMm = targetPositionMm;
        otherwise
            error('Unsupported motor backend kind: %s', motorBackend.kind);
    end
end
