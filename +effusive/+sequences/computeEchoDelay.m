function echoDelayWavelengths = computeEchoDelay(Trans, TW, c0)
% Return the delay from the transmit to the peak of an echo from depth 0.
%
% An echo crosses the lens twice, and its envelope peaks `TW.peak` after the
% start of the waveform, so it reaches its peak `2 * lensCorrection + TW.peak`
% wavelengths of travel after the transmit. As a depth, which is what
% `Receive.startDepth` takes, that is half of it. A VSX simulation of a point
% scatterer gives this delay to within 0.05 wavelengths.
%
% Parameters
% ----------
% Trans : struct
%     Verasonics transducer structure with `units = 'mm'`; `frequency` [MHz] and
%     `lensCorrection` [mm] are used.
% TW : struct
%     Verasonics transmit waveform structure.
% c0 : double
%     Speed of sound [m/s].
%
% Returns
% -------
% echoDelayWavelengths : double
%     Delay as a depth [wavelengths].
%
% Raises
% ------
% effusive:echoDelay:units
%     If `Trans.units` is not `'mm'`.
% effusive:echoDelay:waveform
%     If VSX cannot compute the waveform.
arguments
    Trans (1, 1) struct
    TW (1, 1) struct
    c0 (1, 1) double {mustBePositive}
end
    if ~strcmp(Trans.units, 'mm')
        error('effusive:echoDelay:units', ...
            'Trans.units must be ''mm'', got ''%s''.', Trans.units);
    end
    wavelengthMm = c0 / (Trans.frequency * 1e3);
    lensWavelengths = Trans.lensCorrection / wavelengthMm;
    echoDelayWavelengths = lensWavelengths + pulsePeak(Trans, TW) / 2;
end

function peak = pulsePeak(Trans, TW)
% Return `TW.peak` as VSX computes it, in wavelengths.
%
% `computeTWWaveform` reads `Trans` and `Resource` from the base workspace, and
% may write back `Trans` and, when it lowers the voltage limit, `TPC`. They are
% swapped in for the call and restored after it: VSX calls `computeTWWaveform`
% again at startup (`VsUpdate('TW')`) with the real `Trans` and `TPC`, and that is
% where the voltage limit is applied.
%
% Parameters
% ----------
% Trans : struct
%     Verasonics transducer structure.
% TW : struct
%     Verasonics transmit waveform structure.
%
% Returns
% -------
% peak : double
%     Delay from the start of the waveform to the peak of its envelope
%     [wavelengths].
    names = {'Trans', 'Resource', 'TPC'};
    saved = cell(size(names));
    existed = false(size(names));
    for k = 1:numel(names)
        existed(k) = evalin('base', sprintf('exist(''%s'', ''var'')', names{k})) == 1;
        if existed(k)
            saved{k} = evalin('base', names{k});
        end
    end
    restore = onCleanup(@() restoreBase(names, saved, existed)); %#ok<NASGU>

    assignin('base', 'Trans', Trans);
    assignin('base', 'Resource', struct('Parameters', struct('verbose', 0)));
    evalin('base', 'clear(''TPC'')');
    [~, peak, ~, rc] = computeTWWaveform(TW);
    if rc ~= 0
        error('effusive:echoDelay:waveform', ...
            'VSX could not compute the transmit waveform (computeTWWaveform returned %d).', rc);
    end
end

function restoreBase(names, saved, existed)
% Put back the base-workspace variables that `pulsePeak` swapped out.
%
% Parameters
% ----------
% names : cell
%     Variable names.
% saved : cell
%     Their saved values.
% existed : logical
%     Whether each existed before.
    for k = 1:numel(names)
        if existed(k)
            assignin('base', names{k}, saved{k});
        else
            evalin('base', sprintf('clear(''%s'')', names{k}));
        end
    end
end
