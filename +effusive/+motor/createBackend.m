function motorBackend = createBackend(useDummyMotor)
% Create the requested motor backend.
%
% Parameters
% ----------
% useDummyMotor : logical
%     Whether to create the dummy backend instead of a real motor backend.
%
% Returns
% -------
% motorBackend : struct
%     Motor backend descriptor with fields used by the z-stack runtime.
%
% Raises
% ------
% error
%     If the requested backend cannot be created.
    arguments
        useDummyMotor (1, 1) logical
    end

    if useDummyMotor
        motorBackend = struct( ...
            'kind', 'dummy', ...
            'currentPositionMm', 0.0, ...
            'handle', [] ...
        );
        return;
    end

    % The viewer passes the port chosen in the Z-stack panel when the acquisition
    % starts. Never guess one: the wrong serial device must not receive commands.
    if ~evalin('base', 'exist(''stackMotorPort'', ''var'') == 1')
        error('effusive:motor:noPort', ...
            ['No motor port was chosen. Choose the motor in the Z-stack panel ', ...
             'before starting the acquisition.']);
    end
    motorPort = strtrim(char(string(evalin('base', 'stackMotorPort'))));

    motorHandle = effusive.motor.stpMotor(motorPort);
    currentPositionMm = motorHandle.getCurrentPositionMm();

    motorBackend = struct( ...
        'kind', 'real', ...
        'currentPositionMm', currentPositionMm, ...
        'handle', motorHandle ...
    );
end

