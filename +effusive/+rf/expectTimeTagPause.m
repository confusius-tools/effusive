function expectTimeTagPause()
% Say that the next ensemble is late by design, so that its delay is not counted.
%
% Call it where the hardware stops on purpose: a freeze or resume, or a storage
% re-initialization. See `effusive.rf.nextTimeTagIntegrity`.
%
% Base workspace variables (read and written): `TimeTagIntegrity`, when it exists.

    if evalin('base', 'exist(''TimeTagIntegrity'', ''var'')') ~= 1
        return
    end
    TimeTagIntegrity = evalin('base', 'TimeTagIntegrity');
    TimeTagIntegrity.ignoreNextDelay = true;
    assignin('base', 'TimeTagIntegrity', TimeTagIntegrity);
end
