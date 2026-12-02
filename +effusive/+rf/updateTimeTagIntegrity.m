function updateTimeTagIntegrity()
% Count the time-tag verdict of the ensemble that was just processed.
%
% Notes
% -----
% Does nothing unless `timeTagCheckActive` is true, which is the case on hardware
% only (see `effusive.napari.setup`). The verdict comes from EchoFrame, which
% checks the tag of every event on every channel on the GPU.
%
% Base workspace variables (read): `timeTagCheckActive`, `TimeTagIntegrity`.
%
% Base workspace variables (written): `TimeTagIntegrity`.

    persistent warned
    if ~evalin('base', 'timeTagCheckActive')
        return
    end
    TimeTagIntegrity = evalin('base', 'TimeTagIntegrity');
    try
        report = echoframe_mex('time_tag_report');
    catch ME
        % The check is a diagnostic and must not stop an acquisition.
        if isempty(warned)
            effusive.util.logMessage('RF time-tag report unavailable: %s', ME.message);
            warned = true;
        end
        return
    end
    [TimeTagIntegrity, logLine] = effusive.rf.nextTimeTagIntegrity(TimeTagIntegrity, report);
    assignin('base', 'TimeTagIntegrity', TimeTagIntegrity);
    if ~isempty(logLine)
        effusive.util.logMessage('%s', logLine);
    end
end
