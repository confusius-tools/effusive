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
            'minPositionMm', -inf, ...
            'maxPositionMm', inf, ...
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

    minPositionMm = cfParseOptionalMotorLimit('stackMotorMinMm');
    maxPositionMm = cfParseOptionalMotorLimit('stackMotorMaxMm');
    if minPositionMm > maxPositionMm
        error('Invalid stack motor limits: min %.6f mm is greater than max %.6f mm.', ...
            minPositionMm, maxPositionMm);
    end

    motorHandle = effusive.motor.stpMotor(motorPort);
    currentPositionMm = motorHandle.getCurrentPositionMm();

    motorBackend = struct( ...
        'kind', 'real', ...
        'currentPositionMm', currentPositionMm, ...
        'minPositionMm', minPositionMm, ...
        'maxPositionMm', maxPositionMm, ...
        'handle', motorHandle ...
    );
end


function valueMm = cfParseOptionalMotorLimit(baseVariableName)
    if evalin('base', sprintf('exist(''%s'', ''var'') == 1', baseVariableName))
        rawValue = evalin('base', baseVariableName);
    else
        rawValue = [];
    end

    if isempty(rawValue)
        if contains(lower(baseVariableName), 'min')
            valueMm = -inf;
        else
            valueMm = inf;
        end
        return;
    end

    if ischar(rawValue) || (isstring(rawValue) && isscalar(rawValue))
        valueMm = str2double(rawValue);
    else
        valueMm = double(rawValue);
    end
    % Infinity is no limit of ours: the motor then only refuses what is beyond its
    % own travel.
    if ~isscalar(valueMm) || isnan(valueMm)
        error('Invalid motor limit for %s. Expected a scalar millimeter value.', ...
            baseVariableName);
    end
end
