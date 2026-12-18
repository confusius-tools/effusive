function updateTimeTagIntegrity(RF)
% Count the time-tag verdict of the ensemble that was just processed.
%
% Parameters
% ----------
% RF : int16 matrix
%     The ensemble, read only to name the channels when the channels disagree.
%
% Notes
% -----
% Does nothing unless `timeTagCheckActive` is true, which is the case on hardware
% only (see `effusive.napari.setup`). The verdict comes from EchoFrame, which
% checks the tag of every event on every channel on the GPU.
%
% Base workspace variables (read): `timeTagCheckActive`, `TimeTagIntegrity`, and
% `ReceiveSpec` when channels disagree.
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
        if report.corrupted && report.nChannelDisagreements > 0
            event = double(report.firstDisagreeingEvent);
            nSamples = double(evalin('base', 'ReceiveSpec.nSamples'));
            channels = effusive.rf.channelsOffTag(RF, nSamples, event);
            logLine = sprintf('%s Channels off at event %d: %s.', ...
                logLine, event + 1, channelRanges(channels));
        end
        effusive.util.logMessage('%s', logLine);
    end
end


function text = channelRanges(channels)
% Write channels as ranges, such as `33-64, 97`.
    if isempty(channels)
        text = 'none';
        return
    end
    breaks = [0, find(diff(channels) > 1), numel(channels)];
    parts = cell(1, numel(breaks) - 1);
    for k = 1:numel(parts)
        first = channels(breaks(k) + 1);
        last = channels(breaks(k + 1));
        if first == last
            parts{k} = sprintf('%d', first);
        else
            parts{k} = sprintf('%d-%d', first, last);
        end
    end
    text = strjoin(parts, ', ');
end
